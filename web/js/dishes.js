// Dish photos, and the dishes offered on the home page.
import {el} from './dom.js';

/** "Masala Dosa (Combo)" and "Masala Dosa" share one photo. */
const baseName = name => name.split(' (', 1)[0];

export function dishImage(dishName) {
  const image = el('img');
  image.src = '/static/dishes/' + baseName(dishName).toLowerCase().replaceAll(' ', '-') + '.jpg';
  image.alt = '';
  image.width = 309;
  image.height = 309;
  image.loading = 'lazy';
  image.addEventListener('error', () => image.remove());
  return image;
}

// Every dish here can be ordered by the demo account: Bengaluru, vegetarian, no peanut.
// Prices and restaurants are left out on purpose, because they differ by city.
export const HOME_MENU = [
  {label: 'South Indian', dishes: ['Masala Dosa', 'Idli Sambar', 'Medu Vada', 'Mysore Masala Dosa']},
  {label: 'North Indian', dishes: ['Kadai Paneer', 'Dal Makhani', 'Chole Bhature', 'Paneer Butter Masala']},
  {label: 'Indo-Chinese', dishes: ['Veg Hakka Noodles', 'Chilli Paneer', 'Veg Manchurian', 'Schezwan Fried Rice']},
  {label: 'Street food and sweets', dishes: ['Pani Puri', 'Pav Bhaji', 'Gulab Jamun', 'Rasmalai']},
];
