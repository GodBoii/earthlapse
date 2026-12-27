// Gets photos taken from a plane for "Up close", inside the visitor's browser. page.js starts this worker when a place that
// somebody searched for is on screen. It says whether there are such photos, and gets those of the part that is asked for,
// in the shape of the "close" that ./../close.py makes for the website's own places.
//
// To add a country, add it to COUNTRIES. Its photos have to be free to show, cut out and in someone's video, and its service
// has to answer other websites (CORS). Name it in ../pages/about.html, under "Where a search goes" and "Whose pictures they are".
//
// A worker follows its own security policy and not the page's, so the page itself still talks to its own site only.
"use strict";

const SHEETS = "https://planetarycomputer.microsoft.com/api/stac/v1/search";
const CUTTER = "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox";
const DUTCH = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0";

const RAD = Math.PI / 180;
const DEGREE = 111320;  // metres in a degree of latitude
const ACROSS = 1200;    // pixels to a side of a photo
const SAMPLES = 24;     // points to a side on which to work out how much of the area a sheet reaches
const AT_ONCE = 6;      // requests under way
const PATIENCE = 45000; // milliseconds for one of them
const WAIT = 20000;     // milliseconds after which those that have come will do
const FEWEST = 2;       // years that are worth a button

// `years` finds out which years there are for a box [west, south, east, north], and with which pictures each is put together.
// `finest` is how many metres wide a pixel of theirs is.
const COUNTRIES = [
  {
    // The United States' photos of its farmland, every two or three years, in the public domain. They show the cities too, but
    // not Alaska and Hawaii. https://catalog.data.gov/dataset/national-agriculture-imagery-program-naip-imagery
    bounds: [-125, 24.4, -66.8, 49.5],
    finest: 0.6,
    credit: (years) => `Photos: USDA NAIP ${years}`,
    async years(box) {
      const question = { collections: ["naip"], bbox: box, limit: 200, fields: { include: ["id", "geometry", "properties.datetime"], exclude: ["assets", "links", "bbox"] } };
      const answer = await get(SHEETS, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(question) });
      const years = new Map();
      for (const { id, geometry, properties } of JSON.parse(await answer.text()).features) {
        const taken = properties.datetime.slice(0, 10), year = Number(taken.slice(0, 4));
        if (!years.has(year)) years.set(year, []);
        years.get(year).push({ taken, reach: reached(geometry, box), url: `${CUTTER}/${box}/${ACROSS}x${ACROSS}.webp?collection=naip&item=${id}&assets=image&asset_bidx=image|1,2,3&resampling=bilinear` });
      }
      return [...years].sort(([a], [b]) => a - b).map(([year, sheets]) => ({ year, ...together(sheets) })).filter(({ parts }) => parts);
    },
  },
  {
    // The Netherlands' yearly photos, CC BY 4.0, and the name to give is Beeldmateriaal.nl. The service tells the year of a photo,
    // but not its day. https://data.overheid.nl/en/dataset/54436-luchtfoto-beeldmateriaal-2024-25cm-rgb-open-data
    bounds: [3.3, 50.7, 7.3, 53.6],
    finest: 0.25,
    credit: (years) => `Photos: Beeldmateriaal.nl ${years}, CC BY 4.0`,
    async years([west, south, east, north]) {
      const bbox = [...mercator(west, south), ...mercator(east, north)].join(); // it is quickest on this grid, and over a kilometre there is no difference
      const url = (layer, size) => `${DUTCH}?${new URLSearchParams({
        service: "WMS", version: "1.3.0", request: "GetMap", layers: layer, styles: "", crs: "EPSG:3857", bbox, width: size, height: size, format: "image/jpeg",
      })}`;
      if (await blank(await get(url("2024_ortho25", 40)), 40) > 0.1) return []; // past the border or the coast everything is white
      // This year's come late in the year, and until then the service answers with a message. In 2021 there were only finer ones, from winter.
      const years = Array.from({ length: new Date().getFullYear() - 2015 }, (_, i) => 2016 + i);
      return years.map((year) => ({ year, taken: String(year), parts: [url(year === 2021 ? "2021_orthoHR" : `${year}_ortho25`, ACROSS)] }));
    },
  },
];

// ---- asking other computers ----

let busy = 0;
const line = [];

// What `url` answers, as a Blob. Two tries: a busy server says so now and then.
async function get(url, options) {
  if (busy < AT_ONCE) busy++;
  else await new Promise((turn) => { line.push(turn); });
  try {
    for (let go = 1; ; go++) {
      try {
        const response = await fetch(url, { ...options, signal: AbortSignal.timeout(PATIENCE) });
        if (response.ok) return await response.blob();
        if (response.status < 500 && response.status !== 429) go = 2; // it won't be there later either
        throw new Error(`HTTP ${response.status}`);
      } catch (error) {
        if (go >= 2) throw error;
        await new Promise((over) => { setTimeout(over, 1500); });
      }
    }
  } finally {
    if (line.length) line.shift()();
    else busy--;
  }
}

// ---- where ----

// The area of a timelapse, as ./worker.js cuts it out: a square of `side` metres.
function squareAround([lat, lon], side) {
  const up = side / 2 / DEGREE, across = up / Math.max(Math.cos(lat * RAD), 0.01);
  return [lon - across, lat - up, lon + across, lat + up];
}

// A part of it: `at` is where its middle is, from the left and from the top, and `part` how wide it is, all in parts of the whole.
function partOf([west, south, east, north], [x, y], part) {
  const [wide, high] = [east - west, north - south];
  return [west + (x - part / 2) * wide, north - (y + part / 2) * high, west + (x + part / 2) * wide, north - (y - part / 2) * high].map((degrees) => Number(degrees.toFixed(6)));
}

function mercator(lon, lat) { return [lon, Math.log(Math.tan((45 + lat / 2) * RAD)) / RAD].map((degrees) => (degrees * RAD * 6378137).toFixed(2)); }

// Which points of a grid over the box lie inside a sheet's outline.
function reached(outline, [west, south, east, north]) {
  const shapes = outline.type === "Polygon" ? [outline.coordinates] : outline.coordinates;
  return Array.from({ length: SAMPLES ** 2 }, (_, i) => {
    const lon = west + ((i % SAMPLES) * (east - west)) / (SAMPLES - 1);
    const lat = south + (Math.floor(i / SAMPLES) * (north - south)) / (SAMPLES - 1);
    return shapes.some((rings) => {
      let within = false; // turns over at every line crossed on the way east, those of holes too
      for (const ring of rings) {
        for (let a = 0, b = ring.length - 1; a < ring.length; b = a++) {
          const [xa, ya] = ring[a], [xb, yb] = ring[b];
          if (ya > lat !== yb > lat && lon < ((xb - xa) * (lat - ya)) / (yb - ya) + xa) within = !within;
        }
      }
      return within;
    });
  });
}

// As few of a year's sheets as show the whole box, or nothing if a part of it would stay empty.
function together(sheets) {
  const parts = [], days = [], short = new Set(Array(SAMPLES ** 2).keys());
  const adds = ({ reach }) => [...short].filter((i) => reach[i]).length;
  while (short.size) {
    const best = sheets.reduce((a, b) => (adds(b) > adds(a) ? b : a));
    if (!adds(best)) return {};
    best.reach.forEach((there, i) => { if (there) short.delete(i); });
    parts.push(best.url);
    days.push(best.taken);
  }
  return { parts, taken: days.sort()[0] };
}

// ---- pictures ----

async function pixels(blob, size) {
  const image = await createImageBitmap(blob), pen = new OffscreenCanvas(size, size).getContext("2d", { willReadFrequently: true });
  pen.drawImage(image, 0, 0, size, size);
  image.close();
  return pen.getImageData(0, 0, size, size);
}

// How much of a picture is as white as paper.
async function blank(blob, size) {
  const { data } = await pixels(picture(blob), size);
  let white = 0;
  for (let i = 0; i < data.length; i += 4) if (data[i] + data[i + 1] + data[i + 2] >= 762) white++;
  return white / size ** 2;
}

// A map service says what went wrong in a text that arrives like a picture: then it has no such year.
class NoPicture extends Error {}

function picture(blob) {
  if (!blob.type.startsWith("image/")) throw new NoPicture();
  return blob;
}

// A year's photo. Most are one picture, and stay as they came. The last pixels of a sheet are half black: where several
// meet, two rows of them go.
async function photo(parts) {
  const blobs = (await Promise.all(parts.map((url) => get(url)))).map(picture);
  if (blobs.length === 1) return blobs[0];
  const whole = new OffscreenCanvas(ACROSS, ACROSS), pen = whole.getContext("2d");
  for (const blob of blobs) {
    const sheet = await pixels(blob, ACROSS), there = sheet.data.filter((_, i) => i % 4 === 3);
    const inside = (x, y) => x < 0 || y < 0 || x >= ACROSS || y >= ACROSS || there[y * ACROSS + x] === 255; // at the picture's own rim nothing has to go
    for (let y = 0, i = 0; y < ACROSS; y++) {
      for (let x = 0; x < ACROSS; x++, i++) {
        if (!(inside(x, y) && inside(x - 2, y) && inside(x + 2, y) && inside(x, y - 2) && inside(x, y + 2))) sheet.data[4 * i + 3] = 0;
      }
    }
    const layer = new OffscreenCanvas(ACROSS, ACROSS);
    layer.getContext("2d").putImageData(sheet, 0, 0);
    pen.globalCompositeOperation = "destination-over"; // the first sheet has the most of it
    pen.drawImage(layer, 0, 0);
  }
  return whole.convertToBlob({ type: "image/jpeg", quality: 0.88 });
}

// ---- what page.js asks ----

let whole = null;           // the area of the timelapse
let across = 0;             // and its width in metres
let part = 0;               // how much of that a photo shows
let country = null;
const known = new Map();    // the years of a part of it, once they were asked for

const yearsAt = (at) => {
  const key = at.join();
  if (!known.has(key)) known.set(key, country.years(partOf(whole, at, part)));
  return known.get(key);
};

// { center, across }: are there photos in the middle of it? Then the answer says how big a part they show.
async function offer({ center, across: metres, sure }) {
  [whole, across] = [squareAround(center, metres), metres];
  const inside = ([west, south, east, north]) => whole[0] > west && whole[1] > south && whole[2] < east && whole[3] < north;
  country = COUNTRIES.find(({ bounds }) => inside(bounds));
  if (!country) return;
  part = Math.min(metres / 2, Math.max(1000, metres / 20)) / metres;
  if (sure || (await yearsAt([0.5, 0.5])).length >= FEWEST) postMessage({ part });
}

// { at }: the photos of the part whose middle is there.
async function fetchAt(at) {
  const years = await yearsAt(at), came = [], late = new Set(years.map(({ year }) => year));
  let got = 0, done = false;
  const tell = () => postMessage({ at, got, of: years.length });
  tell();
  const all = Promise.all(years.map(async ({ year, taken, parts }) => {
    try {
      const blob = await photo(parts);
      if (parts.length === 1 && await blank(blob, ACROSS / 10) > 0.1) throw new NoPicture();
      came.push({ year, taken, picture: new FileReaderSync().readAsDataURL(blob) });
      late.delete(year);
    } catch (error) {
      if (error instanceof NoPicture) late.delete(year);
    }
    got++;
    if (!done) tell();
  }));
  await Promise.race([all, new Promise((over) => { setTimeout(over, WAIT); })]);
  if (came.length < FEWEST) await all;
  done = true;
  if (!came.length) return postMessage({ at, none: late.size ? "The photos didn't arrive. Press to try again" : "No photos of this part. Drag to another" });
  const shown = [...came].sort((a, b) => a.year - b.year), missing = [...late].sort();
  const side = part * across, pixel = side / ACROSS, first = shown[0].year, last = shown.at(-1).year;
  const sharper = Math.round(Math.max(10, across / 1000) / Math.max(pixel, country.finest));
  postMessage({ close: {
    kind: "photos", at,
    story: `Photos taken from a plane, about ${sharper} times sharper than the satellite's picture.${missing.length ? ` ${missing.length > 1 ? "Those" : "The one"} of ${missing.join(", ").replace(/, (\d+)$/, " and $1")} didn't arrive in time.` : ""}`,
    box: [at[0] - part / 2, at[1] - part / 2, part, part],
    size_km: [side / 1000, side / 1000], pixel_m: Number(pixel.toFixed(2)), shape: [ACROSS, ACROSS], months: "", years: shown,
    credit: country.credit(first === last ? first : `${first}–${last}`),
    lost: missing.length > 0,
  } });
}

onmessage = async ({ data }) => {
  if (data.center) return offer(data).catch(() => { /* then there is no button */ });
  try {
    await fetchAt(data.at);
  } catch {
    known.delete(data.at.join());
    postMessage({ at: data.at, none: "The photos didn't arrive. Press to try again" });
  }
};
