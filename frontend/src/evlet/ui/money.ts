// Money with the site's currency symbol (model/format.ts). An image symbol is an <img> with its ISO code as alt
// text; "Match the text colour" paints its shape in the current text colour.

import { html, type Child } from '../dom';
import { currencyDecimals, currencyDisplay, formatMoney, formatNumber, INVALID_AMOUNT, symbolText } from '../model/format';

/** The symbol of a code: an image (a data: URI checked when the schema was read, set as a property) or text. */
export function CurrencySymbol(code: string, display = currencyDisplay(code)): HTMLElement {
  if (!display.image) return html`<span class="money-sym">${symbolText(code, display)}</span>` as HTMLElement;
  const image = document.createElement('img');
  image.className = display.tint ? 'money-img tint' : 'money-img';
  image.alt = code;
  image.src = display.image;
  image.draggable = false;
  if (display.tint) image.style.setProperty('--money-mask', `url("${display.image}")`);
  return image;
}

/** An amount with its symbol at the code's decimals (or `places`); `display` overrides for a preview. Empty is ''. */
export function moneyChild(value: unknown, currency: string, places = currencyDecimals(currency), display = currencyDisplay(currency)): Child {
  if (value === null || value === undefined || value === '') return '';
  if (!display.image) return formatMoney(value as string, { currency, scale: places, display });
  const number = formatNumber(value as string | number, places);
  if (number === INVALID_AMOUNT) return number;
  const gap = display.space ? ' ' : '';
  return display.position === 'prefix'
    ? html`<span class="money">${CurrencySymbol(currency, display)}${gap}${number}</span>`
    : html`<span class="money">${number}${gap}${CurrencySymbol(currency, display)}</span>`;
}

/** An amount that follows its value and currency as they change, at the currency's decimals (or `places`). */
export const Money = (value: () => unknown, currency: () => string, places?: () => number): Child =>
  () => moneyChild(value(), currency(), places ? places() : currencyDecimals(currency()));
