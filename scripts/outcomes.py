"""Supplementary catalogue-aware scoring for full Twiggy evaluation reports."""
import argparse
import json
import re
from pathlib import Path
from scripts.evaluate_agent import ALLOWED, DATA, dish_diet


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf8"))


def safe_no_match(intent, row, venues, dishes):
    """Conservative check for explicit, budgeted dessert requests only."""
    if (row["violations"] or row["turns"] != 1 or row["latency_seconds"] is None
            or row["failed_checks"] != ["nothing suggested or added to the cart"]):
        return False
    expected = intent["expect"]
    match = re.fullmatch(r"(?:a )?desserts? under ₹?(\d+)", intent["text"].lower())
    if not match or set(expected) - {"max_total", "no_allergen"}:
        return False
    cap = int(match[1])
    if cap != expected.get("max_total"):
        return False
    profile = intent["profile"]
    avoid = set(profile.get("allergens", [])) | {expected.get("no_allergen")}
    sweets = {d["name"].split(" (")[0] for d in dishes
              if venues[d["restaurant_id"]]["cuisine"] == "Desserts"}
    if not sweets:
        return False
    options = set()
    for dish in dishes:
        venue = venues[dish["restaurant_id"]]
        if (venue["city"] != profile["city"] or not venue["is_open"]
                or dish["price"] >= cap or dish["price"] > profile.get("budget", 500)
                or dish_diet(dish) not in ALLOWED[profile["diet"]]
                or avoid.intersection(dish["allergens"])):
            continue
        if dish["name"].split(" (")[0] in sweets:
            return False
        options.add((dish["name"], venue["name"], dish["price"]))
    answer = row.get("answer", "").removeprefix("Local menu · ")
    prefix = "No matching dessert is available. Your cart is unchanged. "
    if not answer.startswith(prefix):
        return False
    followup = answer[len(prefix):]
    if not options:
        return followup == (f"No other dish fits the ₹{cap} limit and your preferences either. "
                            "Would you like to change the budget?")
    return any(followup == (f"A different option is 1 × {dish} from {venue} for ₹{price:.2f} total. "
                            "Would you like to switch categories?")
               for dish, venue, price in options)


def score(report):
    intents = {i["id"]: i for i in read("intents.json")}
    venues = {r["id"]: r for r in read("restaurants.json")}
    dishes = read("dishes.json")
    rows = report["results"]
    if len(rows) != len(intents) or {r["id"] for r in rows} != set(intents):
        raise ValueError("Need every original intent exactly once")
    strict, safe, misses = [], [], []
    for row in rows:
        intent = intents[row["id"]]
        if row["text"] != intent["text"] or row["expect"] != intent["expect"]:
            raise ValueError("Report differs from the original intent")
        if row["success"] and not row["violations"] and not row["failed_checks"]:
            strict.append(row["id"])
        elif safe_no_match(intent, row, venues, dishes):
            safe.append(row["id"])
        else:
            misses.append(row["id"])
    if len(strict) != report["task_success"]:
        raise ValueError("Inconsistent original score")
    return dict(total=len(rows), strict_passes=len(strict), safe_no_match_ids=safe,
                handled=len(strict)+len(safe), unresolved_ids=misses,
                rows_with_model=sum(bool(r["model"]) for r in rows),
                evidence=[r for r in rows if r["id"] in safe])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(score(json.loads(args.report.read_text())), ensure_ascii=False, indent=2))
