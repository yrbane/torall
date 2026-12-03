// Génère src/extension/ui/static/world.json : contours simplifiés des pays
// (projection équirectangulaire 1000x500), centre et nom français, indexés par
// code ISO à deux lettres — celui que Tor renvoie pour ses relais.
//
// Outil de développement, à relancer seulement pour régénérer la carte :
//   npm install --no-save world-atlas topojson-client i18n-iso-countries
//   node tools/build-world.mjs
// Sources : Natural Earth (domaine public) via world-atlas, i18n-iso-countries.
import {createRequire} from 'node:module';
import {writeFileSync} from 'node:fs';

const require = createRequire(import.meta.url);
const topojson = require('topojson-client');
const countries = require('i18n-iso-countries');
countries.registerLocale(require('i18n-iso-countries/langs/fr.json'));

const WIDTH = 1000;
const HEIGHT = 500;
const OUT = new URL('../src/extension/ui/static/world.json', import.meta.url);

const project = ([lon, lat]) => [
    Math.round((lon + 180) / 360 * WIDTH * 10) / 10,
    Math.round((90 - lat) / 180 * HEIGHT * 10) / 10,
];

function polygons(geometry) {
    if (!geometry) return [];
    return geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
}

function ringArea(ring) {
    let area = 0;
    for (let i = 0; i < ring.length - 1; i++)
        area += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
    return Math.abs(area) / 2;
}

// Centre du plus grand polygone (la métropole plutôt que l'outre-mer).
function center(geometry) {
    const rings = polygons(geometry).map(polygon => polygon[0].map(project));
    if (!rings.length) return null;
    const ring = rings.reduce((a, b) => (ringArea(a) >= ringArea(b) ? a : b));
    // Polygone à cheval sur l'antiméridien (Russie) : la formule du centroïde
    // s'y égare, on prend le point médian.
    const xs = ring.map(p => p[0]).sort((a, b) => a - b);
    if (xs.at(-1) - xs[0] > WIDTH / 2) {
        const ys = ring.map(p => p[1]).sort((a, b) => a - b);
        return [Math.round(xs[xs.length >> 1]), Math.round(ys[ys.length >> 1])];
    }
    // Centroïde pondéré par l'aire (formule du polygone).
    let area = 0;
    let cx = 0;
    let cy = 0;
    for (let i = 0; i < ring.length - 1; i++) {
        const cross = ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
        area += cross;
        cx += (ring[i][0] + ring[i + 1][0]) * cross;
        cy += (ring[i][1] + ring[i + 1][1]) * cross;
    }
    if (area === 0) return [Math.round(ring[0][0]), Math.round(ring[0][1])];
    return [Math.round(cx / (3 * area)), Math.round(cy / (3 * area))];
}

function path(geometry) {
    return polygons(geometry)
        .map(polygon => {
            let points = polygon[0].map(project);
            // Anneau à cheval sur l'antiméridien : on déroule sa partie ouest
            // au-delà du bord droit plutôt que de tracer un trait en travers.
            if (points.some((p, i) => i > 0 && Math.abs(p[0] - points[i - 1][0]) > WIDTH / 2))
                points = points.map(p => (p[0] < WIDTH / 2 ? [Math.round((p[0] + WIDTH) * 10) / 10, p[1]] : p));
            points = points
                .filter((p, i, all) => i === 0 || p[0] !== all[i - 1][0] || p[1] !== all[i - 1][1]);
            return points.length < 3 ? '' : `M${points.map(p => p.join(',')).join('L')}Z`;
        })
        .join('');
}

function features(file) {
    const topology = require(file);
    return topojson.feature(topology, topology.objects.countries).features;
}

const result = {};
for (const [alpha2, name] of Object.entries(countries.getNames('fr'))) {
    if (alpha2 !== 'AQ') result[alpha2.toLowerCase()] = {n: name, d: '', c: null};
}

// Contours à basse résolution ; centres complétés par la résolution moyenne
// pour les petits pays absents de la première (Singapour, Malte…).
for (const [file, withPath] of [['world-atlas/countries-50m.json', false], ['world-atlas/countries-110m.json', true]]) {
    for (const feature of features(file)) {
        const alpha2 = countries.numericToAlpha2(String(feature.id).padStart(3, '0'));
        const entry = alpha2 && result[alpha2.toLowerCase()];
        if (!entry) continue;
        entry.c = center(feature.geometry) ?? entry.c;
        if (withPath) entry.d = path(feature.geometry);
    }
}

writeFileSync(OUT, JSON.stringify({width: WIDTH, height: HEIGHT, countries: result}));
const all = Object.values(result);
console.log(`${all.length} pays, ${all.filter(c => c.d).length} contours, ${all.filter(c => c.c).length} centres`);
