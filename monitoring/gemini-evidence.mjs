const sites = {
  ja: 'https://www.contevanou.com',
  en: 'https://en.contevanou.com',
};
const storeLinks = {
  '/pages/access': 'access',
  '/pages/visit-reservation': 'visit',
  '/pages/inquiry': 'inquiry',
  '/pages/japan-tax-free-watch-jewelry-dealer': 'tax-free',
};
const availabilityValues = {
  InStock: 'in_stock',
  OutOfStock: 'out_of_stock',
  SoldOut: 'sold_out',
  PreOrder: 'preorder',
  BackOrder: 'backorder',
  InStoreOnly: 'in_store_only',
  Discontinued: 'discontinued',
  LimitedAvailability: 'limited_availability',
};
const specLabels = {
  caseDiameter: /^(?:case diameter|ケース径|ケース直径)$/i,
  caseThickness: /^(?:case thickness|thickness|ケース厚|ケースの厚さ|厚さ|厚み|総厚)$/i,
  caseWidth: /^(?:case width|横径)$/i,
  caseSize: /^(?:case size|case dimensions|case(?: \(material, case diameter, thickness\))?|ケース(?:サイズ|寸法)?|ケース\(素材・ケース径・厚\))$/i,
  caseMaterial: /^(?:case material|watch material|ケース素材|ケース材質|時計素材)$/i,
  movement: /^(?:movement|ムーブメント|駆動方式)$/i,
  waterResistance: /^(?:water resistance|water-resistant|(?:日常生活)?防水(?:性能|性)?)$/i,
  calibre: /^(?:calib(?:re|er)|キャリバー)$/i,
  powerReserve: /^(?:power reserve|パワーリザーブ|駆動時間)$/i,
  dial: /^(?:dial(?: colou?r)?|文字盤(?:の色|カラー)?)$/i,
};
const visualCues = {
  front_view: /\bfront(?: view|-facing)?\b|正面/i,
  side_view: /\b(?:side view|on its side|from the side)\b|側面|横から|横向き/i,
  angled_view: /\b(?:angled view|at an angle|three-quarter view)\b|斜め/i,
  close_up: /\b(?:close[ -]up|detail view|macro view)\b|接写|拡大/i,
  exhibition_caseback: /\b(?:exhibition|display|see-through|transparent) (?:case ?)?back\b|シースルーバック|裏蓋越し/i,
  caseback: /\bcase ?back\b|裏蓋/i,
  movement: /\b(?:movement|calib(?:re|er))\b|ムーブメント/i,
  rotor: /\b(?:micro[- ]?rotor|rotor)\b|ローター/i,
  bracelet: /\bbracelet\b|ブレスレット/i,
  clasp: /\b(?:clasp|buckle)\b|バックル|尾錠/i,
  strap: /\bstrap\b|ストラップ/i,
  crown: /\bcrown\b|リューズ/i,
  pushers: /\bpush(?:ers?|[- ]buttons?)\b|プッシュボタン/i,
  dial: /\bdial\b|文字盤|ダイヤル/i,
  handless_dial: /\bhandless dial\b|針のない文字盤/i,
  star_map_dial: /\b(?:star map|starry[ -]sky) dial\b|星図文字盤|星空文字盤/i,
  date_display: /\bdate (?:display|window)\b|日付表示/i,
  subdials: /\bsub[ -]?dials?\b|サブダイヤル|サブダイアル/i,
};
const colors = {
  blue_green: /\b(?:blue[- ]green|teal)\b|青緑/i,
  blue: /\bblue\b(?![- ]green)|青(?!緑)|水色|ブルー/i,
  green: /(?<!blue[- ])\bgreen\b|(?<!青)緑|グリーン/i,
  white: /\bwhite\b|白|ホワイト/i,
  black: /\bblack\b|黒|ブラック/i,
  silver: /\bsilver\b|銀色|シルバー/i,
  gold: /\bgold\b|金色|ゴールド/i,
  brown: /\bbrown\b|茶色|ブラウン/i,
  purple: /\bpurple\b|紫|パープル/i,
  malachite: /\bmalachite\b|マラカイト/i,
  skeleton: /\b(?:openworked|skeleton)\b|スケルトン|透かし/i,
};
const maxPageBytes = 2_000_000;
const maxScriptChars = 256_000;
export class StorefrontEvidenceError extends Error {
  constructor(kind, reason) {
    super(reason);
    this.name = 'StorefrontEvidenceError';
    this.kind = kind;
    this.reason = reason;
  }
}
const ineligible = (locale, reason) => new StorefrontEvidenceError('ineligible', `storefront_${locale}_${reason}`);
const transient = (locale, reason) => new StorefrontEvidenceError('transient', `storefront_${locale}_${reason}`);
const htmlType = response => /^text\/html\b/i.test(response.headers.get('content-type') || '');
const noindex = value => /(?:^|[\s,:;])(?:noindex|none)(?=$|[\s,;])/i.test(value || '');
const noAiInput = value => /(?:^|[,\s])ai-input\s*=\s*no(?:$|[,\s])/i.test(value || '');
const dialPhrases = {
  en: /\b(?:(?:patterned|textured|striped) )?(?:pale |light |deep |dark )?(?:blue[- ]green|blue|teal|green|white|black|silver|gold|brown|purple|malachite)(?:[- ](?:tone|toned|colored|coloured|gradient|textured|patterned|striped|colored))? dial\b/gi,
  ja: /(?:青緑|青|水色|ブルー|緑|グリーン|白|ホワイト|黒|ブラック|銀色|シルバー|金色|ゴールド|茶色|ブラウン|紫|パープル|マラカイト)(?:色)?(?:の)?(?:模様入り|グラデーション)?(?:文字盤|ダイヤル)/g,
};
const compact = value => typeof value === 'string' ? value.normalize('NFKC').replace(/\s+/g, ' ').trim() : '';

// Brand and product names are short catalog fields from Product structured data.
// Ignore suspicious text instead of sending a substring or logging the source.
function catalogText(value, max) {
  const text = compact(value);
  if (!text || text.length > max || !/^[\p{L}\p{N} .,'’+&()＆・ー\-_/–×]+$/u.test(text)) return '';
  return text;
}

function reference(value) {
  const text = compact(value);
  return text.length <= 64 && /^[A-Z0-9][A-Z0-9._ -]*$/i.test(text) && /[0-9_-]/.test(text) ? text : '';
}

function urlFor(value, base) {
  try { return new URL(value, base); } catch { return null; }
}

function cleanLink(value, base) {
  const link = urlFor(value, base);
  if (!link || link.origin !== new URL(base).origin || link.username || link.password || link.search || link.hash) {
    return null;
  }
  return link;
}

async function storefrontFetch(url, fetchImpl, method = 'GET') {
  return fetchImpl(url, {
    method,
    redirect: 'manual',
    credentials: 'omit',
    headers: { Accept: 'text/html', 'User-Agent': 'Contevanou-SEOMonitor/1.0 (+https://www.contevanou.com/)' },
    signal: AbortSignal.timeout(12_000),
  });
}

async function pageBody(response, locale) {
  if (!response.body) throw ineligible(locale, 'body_missing');
  if (Number(response.headers.get('content-length')) > maxPageBytes) throw ineligible(locale, 'body_too_large');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let html = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return html + decoder.decode();
      bytes += value.byteLength;
      if (bytes > maxPageBytes) {
        await reader.cancel();
        throw ineligible(locale, 'body_too_large');
      }
      html += decoder.decode(value, { stream: true });
    }
  } catch (error) {
    if (error instanceof StorefrontEvidenceError) throw error;
    throw transient(locale, 'body_unavailable');
  } finally {
    reader.releaseLock();
  }
}

function addStructuredProduct(data, value) {
  const graph = value?.['@graph'];
  const objects = Array.isArray(value) ? value : [value, ...(Array.isArray(graph) ? graph : [])];
  for (const entry of objects) {
    if ([entry?.['@type']].flat().includes('Product')) data.products.push(entry);
  }
}

function imageObservation(element, url) {
  const src = urlFor(element.getAttribute('src') || element.getAttribute('data-src'), url);
  if (!src || src.protocol !== 'https:' || src.username || src.password) return null;
  const fromStore = Object.values(sites).includes(src.origin) && /^\/cdn\/shop\/(?:files|products)\//.test(src.pathname);
  const fromCdn = src.hostname === 'cdn.shopify.com' && /^\/s\/files\//.test(src.pathname);
  if (!fromStore && !fromCdn) return null;

  const alt = compact(element.getAttribute('alt'));
  const cues = Object.entries(visualCues).filter(([, pattern]) => pattern.test(alt)).map(([cue]) => cue);
  // A catalog color is only exposed when the existing ALT assigns it to the dial.
  for (const pattern of Object.values(dialPhrases)) {
    for (const [phrase] of alt.matchAll(pattern)) {
      for (const [color, matcher] of Object.entries(colors)) {
        if (matcher.test(phrase)) cues.push(`${color}_dial`);
      }
    }
  }
  return {
    path: src.pathname,
    alt: [...new Set(cues)].join(', '),
    altLength: alt.length,
    altLanguage: /[\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Han}]/u.test(alt) ? 'ja' : cues.length ? 'en' : 'unknown',
  };
}

function parseProduct(html, url) {
  const data = { canonicals: [], products: [], images: new Map(), links: new Set(), rows: [], robots: [], titleLength: 0 };
  const collectText = onEnd => ({
    element(element) {
      const parsed = { value: '' };
      element.onEndTag(() => onEnd(parsed.value));
      this.current = parsed;
    },
    text(text) {
      this.append(text.text);
    },
    append(text) {
      if (this.current && this.current.value.length <= maxScriptChars) this.current.value += text;
    },
  });
  const parseJson = raw => {
    if (raw.length > maxScriptChars) return;
    try { addStructuredProduct(data, JSON.parse(raw)); } catch { /* Ignore an unrelated structured-data block. */ }
  };
  const specTable = {
    element(element) {
      this.row = [];
      const row = this.row;
      element.onEndTag(() => { if (row.length) data.rows.push(row); });
    },
  };
  const specCells = collectText(value => {
    if (specTable.row && specTable.row.length < 3) specTable.row.push(value);
  });
  const specParagraphs = collectText(value => {
    for (const line of value.split('\n')) {
      if (Object.values(specLabels).some(pattern => pattern.test(specLine(line)[0]))) data.rows.push([line]);
    }
  });
  const parser = new HTMLRewriter()
    .on('html', { element: element => { data.language = element.getAttribute('lang'); } })
    .on('head link[rel="canonical"]', { element: element => { data.canonicals.push(element.getAttribute('href')); } })
    .on('head meta', { element(element) {
      const name = (element.getAttribute('name') || '').toLowerCase();
      if (['robots', 'googlebot'].includes(name)) data.robots.push(element.getAttribute('content'));
      if (name === 'description') data.metaDescriptionLength = compact(element.getAttribute('content')).length;
    } })
    .on('head title', collectText(value => { data.titleLength = compact(value).length; }))
    .on('script[type="application/ld+json"]', collectText(parseJson))
    .on('main [id^="MediaGallery-"] .product__media-item img', { element(element) {
      if (data.images.size >= 12) return;
      const image = imageObservation(element, url);
      if (image && !data.images.has(image.path)) data.images.set(image.path, image);
    } })
    .on('main .product__description tr', specTable)
    .on('main .product__description tr th', specCells)
    .on('main .product__description tr td', specCells)
    .on('main .product__description tr td br', { element: () => specCells.append('\n') })
    .on('main .product__description p', specParagraphs)
    .on('main .product__description li', specParagraphs)
    .on('main .product__description p br', { element: () => specParagraphs.append('\n') })
    .on('main a[href]', { element(element) {
      const link = cleanLink(element.getAttribute('href'), url);
      if (link) data.links.add(link.pathname);
    } });
  return parser.transform(new Response(html)).text().then(() => data);
}

function specLine(raw) {
  const line = compact(raw).replace(/^[-・•]\s*/, '');
  const delimiter = line.indexOf(':');
  return delimiter > 0 ? [line.slice(0, delimiter).trim(), line.slice(delimiter + 1).trim()] : [];
}

function oneCellSpecs(raw) {
  const values = [];
  let inCaseSection = false;
  for (const line of raw.split('\n')) {
    const text = compact(line);
    const section = /^[\[【]([A-Z]+)[\]】]$/.exec(text);
    if (section) inCaseSection = section[1] === 'CASE';
    const pair = specLine(line);
    if (pair.length) values.push(pair);
    const measurement = /^(?:[-・•]\s*)?(\d{1,3}(?:\.\d{1,2})?\s*mm)\s*\((?:diameter|径)\)\s*(\d{1,3}(?:\.\d{1,2})?\s*mm)\s*\((?:thickness|厚)\)/i.exec(compact(line));
    if (measurement) values.push(['case diameter', measurement[1]], ['case thickness', measurement[2]]);
    const water = /(?:^[-・•]?\s*|,\s*)(?:water resistance(?: to)?|water-resistant|(?:日常生活)?防水(?:性能|性)?)\s*[:]?\s*(\d+\s*(?:bar|atm|気圧|m\b))/i.exec(compact(line));
    if (water) values.push(['water resistance', water[1]]);
    const movement = /^(?:[-・•]\s*)?((?:automatic|自動巻(?:式)?|calib(?:re|er)|キャリバー)\s*[A-Z0-9.-]{2,15}(?:\s*:\s*automatic|\s*:\s*自動巻き)?)(?:[ ,:、(（]|$)/i.exec(compact(line));
    if (movement) values.push(['movement', movement[1]]);
    const material = /^(?:[-・•]\s*)?(stainless steel|ステンレススチール|ステンレススティール)$/i.exec(text);
    if (inCaseSection && material) values.push(['case material', material[1]]);
  }
  return values;
}

function specValue(key, value) {
  const text = compact(value);
  if (!text || text.length > 220) return '';
  const measurements = /(?<![\d.])([0-9]{1,3}(?:\.[0-9]{1,2})?)\s*(?:mm|ミリメートル)/gi;
  if (['caseDiameter', 'caseThickness', 'caseWidth', 'caseSize'].includes(key)) {
    const measured = [...text.matchAll(measurements)].slice(0, 4);
    if (key === 'caseSize' && measured.length === 1) {
      const combined = /(?<![\d.])(\d{1,3}(?:\.\d{1,2})?)\s*(?:mm)?\s*[×x]\s*(?:[縦横幅厚総径高さ]{1,4}\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*(?:(?:mm)?\s*[×x]\s*(?:[縦横幅厚総径高さ]{1,4}\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*)?mm/i.exec(text);
      if (combined) return combined.slice(1).filter(Boolean).map(number => `${number} mm`).join(' × ');
    }
    return measured.map(match => `${match[1]} mm`).join(' × ');
  }
  if (key === 'waterResistance') {
    return [...text.matchAll(/([0-9]{1,4}(?:\.[0-9])?)\s*(bar|atm|気圧|m\b|メートル)/gi)]
      .slice(0, 2).map(match => `${match[1]} ${match[2].toLowerCase()}`).join(' / ');
  }
  if (key === 'powerReserve') {
    const hours = /([0-9]{1,3})\s*(?:hours?|hrs?|h\b|時間)/i.exec(text)?.[1];
    return hours ? `${hours} h` : '';
  }
  if (key === 'caseMaterial') {
    if (/stainless steel|ステンレス/i.test(text)) return /316l/i.test(text) ? '316L stainless steel' : 'stainless steel';
    for (const [material, pattern] of Object.entries({ titanium: /\btitanium\b|チタン/i, gold: /\b18[ctk]\s?gold\b|18[ctk]金|金無垢/i, ceramic: /\bceramic\b|セラミック/i, platinum: /\bplatinum\b|プラチナ/i })) {
      if (pattern.test(text)) return material;
    }
  }
  if (key === 'movement' || key === 'calibre') {
    const movements = { automatic: /\bautomatic\b|自動巻/i, manual_winding: /\b(?:manual winding|hand[ -]wound)\b|手巻/i, quartz: /\bquartz\b|クォーツ|クオーツ/i, mechanical: /\bmechanical\b|機械式/i };
    const types = Object.entries(movements).filter(([, pattern]) => pattern.test(text)).map(([type]) => type);
    const calibres = text.match(/\b(?:X-Nihilo|[A-Z][A-Z0-9]{0,6}\d[A-Z0-9.-]{0,10}|\d{2,4}[A-Z][A-Z0-9.-]{0,10})\b/g) || [];
    return [...types, ...calibres.slice(0, 2)].join(' / ');
  }
  if (key === 'dial') return Object.entries(colors).filter(([, pattern]) => pattern.test(text)).map(([color]) => color).join(' / ');
  return '';
}

function extractFacts(product, rows, url, locale) {
  const brand = catalogText(product.brand?.name || product.brand, 64);
  const sku = reference(product.sku);
  const mpn = reference(product.mpn);
  if (!brand) throw ineligible(locale, 'brand_unavailable');
  if (!sku && !mpn) throw ineligible(locale, 'reference_unavailable');
  const offers = [product.offers].flat().filter(offer => {
    if (!offer || ![offer['@type']].flat().includes('Offer')) return false;
    const target = urlFor(offer.url || url, url);
    return target && target.origin === new URL(url).origin && target.pathname === new URL(url).pathname;
  });
  const facts = { brand, ...(sku && { sku }), ...(mpn && { mpn }), specs: {} };
  // Prefer omission for multi-variant disagreements or unsupported offer states.
  if (offers.length === 1) {
    const [offer] = offers;
    const price = Number(offer.price);
    if (offer.price !== '' && Number.isFinite(price) && price > 0 && offer.priceCurrency === 'JPY') {
      facts.price = price;
      facts.currency = 'JPY';
    }
    const availability = /^https?:\/\/schema\.org\/([A-Za-z]+)$/.exec(offer.availability || '')?.[1];
    if (Object.hasOwn(availabilityValues, availability)) facts.availability = availabilityValues[availability];
  }
  const values = rows.flatMap(row => row.length === 1 ? oneCellSpecs(row[0]) : [row]);
  if (Array.isArray(product.additionalProperty)) {
    values.push(...product.additionalProperty.map(p => [p?.name, p?.value]));
  }
  for (const key of Object.keys(specLabels)) {
    const entries = values.filter(([name, value]) => value && specLabels[key].test(compact(name)));
    // Visible specification-table rows take precedence over generic metadata labels.
    const normalized = entries.map(([, raw]) => specValue(key, raw)).filter(Boolean);
    if (normalized.length) facts.specs[key] = normalized[0];
  }
  return facts;
}

async function checkLink(url, kind, linked, fetchImpl) {
  try {
    const response = await storefrontFetch(url, fetchImpl, 'HEAD');
    if (response.status === 200 && htmlType(response) && !noindex(response.headers.get('x-robots-tag'))) {
      return { url, kind, linked };
    }
  } catch { /* A temporarily unavailable target must not become a link recommendation. */ }
  return null;
}

async function loadLocale(handle, locale, fetchImpl) {
  const origin = sites[locale];
  const url = `${origin}/products/${handle}`;
  let response;
  try { response = await storefrontFetch(url, fetchImpl); } catch { throw transient(locale, 'network'); }
  if (response.status === 429) throw transient(locale, 'http_rate_limited');
  if (response.status >= 500 || [408, 425].includes(response.status)) throw transient(locale, 'http_unavailable');
  if (response.headers.get('cf-mitigated') === 'challenge') throw ineligible(locale, 'http_challenge');
  if ([401, 403].includes(response.status)) throw ineligible(locale, 'http_denied');
  if ([404, 410].includes(response.status)) throw ineligible(locale, 'http_not_found');
  if (response.status >= 300 && response.status < 400) throw ineligible(locale, 'http_redirect');
  if (response.status !== 200) throw ineligible(locale, 'http_status');
  if (!htmlType(response)) throw ineligible(locale, 'content_type');
  if (noindex(response.headers.get('x-robots-tag'))) throw ineligible(locale, 'robots_http');
  if (noAiInput(response.headers.get('content-signal'))) throw ineligible(locale, 'ai_input_denied');
  const html = await pageBody(response, locale);
  let data;
  try { data = await parseProduct(html, url); } catch { throw ineligible(locale, 'html_parser'); }
  if (!data.canonicals.length) throw ineligible(locale, 'canonical_missing');
  if (data.canonicals.length !== 1) throw ineligible(locale, 'canonical_multiple');
  if (data.canonicals[0] !== url) throw ineligible(locale, 'canonical_mismatch');
  if (data.robots.some(noindex)) throw ineligible(locale, 'robots_html');
  if ((data.language || '').toLowerCase().split('-')[0] !== locale) throw ineligible(locale, 'language_mismatch');
  if (!data.products.length) throw ineligible(locale, 'product_schema_missing');
  const product = data.products.find(entry => entry.url === url);
  if (!product) throw ineligible(locale, 'product_schema_mismatch');
  const title = catalogText(product.name, 180);
  if (!title) throw ineligible(locale, 'title_unavailable');
  const facts = extractFacts(product, data.rows, url, locale);
  const collection = cleanLink(product.brand?.url, url);
  const candidates = { ...storeLinks };
  if (collection && /^\/collections\/[a-z0-9][a-z0-9-]*$/.test(collection.pathname)) candidates[collection.pathname] = 'brand';
  const links = (await Promise.all(Object.entries(candidates).map(([path, kind]) =>
    checkLink(`${origin}${path}`, kind, data.links.has(path), fetchImpl)))).filter(Boolean);
  return {
    url,
    title,
    titleLength: data.titleLength,
    metaDescriptionLength: data.metaDescriptionLength || 0,
    facts,
    images: [...data.images.values()],
    links,
  };
}

export async function loadPublicProductEvidence(handle, fetchImpl = fetch) {
  if (typeof handle !== 'string' || !/^[a-z0-9][a-z0-9-]{0,139}$/.test(handle)) {
    throw new StorefrontEvidenceError('ineligible', 'storefront_invalid_handle');
  }
  const [ja, en] = await Promise.all([loadLocale(handle, 'ja', fetchImpl), loadLocale(handle, 'en', fetchImpl)]);
  const ids = new Map();
  for (const locale of [ja, en]) {
    // Cross-locale IDs identify a matched photo without exposing its CDN path.
    locale.images = locale.images.map(({ path, ...image }) => {
      if (!ids.has(path)) ids.set(path, `image-${ids.size + 1}`);
      return { id: ids.get(path), ...image };
    });
  }
  return { handle, ja, en };
}
