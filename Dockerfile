FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000 TWIGGY_DB=/data/twiggy.db
WORKDIR /srv/twiggy
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt && useradd --create-home twiggy && mkdir /data && chown twiggy /data
COPY app/ app/
COPY scripts/ scripts/
COPY web/ web/
COPY data/twiggy_genie_v1/ data/twiggy_genie_v1/
USER twiggy
EXPOSE 8000
CMD ["python", "-m", "scripts.serve"]
