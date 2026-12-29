// The record's image left of its title.

import { html, type Child } from '../dom';

/** A record image's picture when the value is a URL, path or {url}; null for an attachment id. */
export function imageSource(value: unknown): string | null {
  const url = typeof value === 'string' ? value : value && typeof value === 'object' && typeof (value as { url?: unknown }).url === 'string' ? (value as { url: string }).url : '';
  return /^(https?:\/\/|\/(?!\/)|data:image\/)/i.test(url.trim()) ? url.trim() : null;
}

/** The record image left of the title: a square thumbnail, or a round avatar for a person. Nothing without a picture. */
export function RecordImage(source: () => string | null, props: { round: boolean; label: () => string }): Child {
  return () => {
    const src = source();
    return src ? html`<img class="doc-img-pic" class:round=${props.round} src=${src} alt=${props.label} width="36" height="36" loading="lazy" />` : null;
  };
}
