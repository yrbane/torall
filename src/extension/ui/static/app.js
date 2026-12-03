// torall — interface de réglages. Sans dépendance ni ressource externe.
'use strict';

const SVG_NS = 'http://www.w3.org/2000/svg';
const POLL_MS = 2000;
const WORLD = {x: 0, y: 28, w: 1000, h: 340};   // coupe les pôles, où il n'y a pas de relais
const ROLES = [
    {id: 'guard', name: 'Entrée', knows: 'Voit votre adresse IP. Ne voit ni vos sites ni vos données.'},
    {id: 'middle', name: 'Milieu', knows: 'Ne voit ni votre adresse ni vos sites : il relaie à l\'aveugle.'},
    {id: 'exit', name: 'Sortie', knows: 'Voit les sites contactés, pas votre adresse. C\'est son adresse IP que les sites voient.'},
];

const $ = id => document.getElementById(id);
let token = '';
let world = {};
let schema = {groups: [], settings: []};
let saved = null;          // réglages enregistrés côté serveur
let draft = null;          // réglages en cours d'édition
let state = {running: false};
let exitCounts = null;     // relais de sortie par pays, quand Tor les connaît
let selectedCircuit = null;
let wholeWorld = false;    // carte dézoomée à la demande
let stopped = false;
let lastSample = null;
const rates = {down: [], up: []};
const refreshers = [];     // fonctions qui redessinent chaque réglage

// --- utilitaires ---

function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
        if (key === 'class') el.className = value;
        else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
        else if (value === true) el.setAttribute(key, '');
        else if (value !== false && value != null) el.setAttribute(key, value);
    }
    el.append(...children.filter(child => child != null));
    return el;
}

function svg(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
}

function flag(cc) {
    if (!/^[a-z]{2}$/.test(cc)) return '🏳️';
    return String.fromCodePoint(...[...cc.toUpperCase()].map(c => 0x1F1A5 + c.charCodeAt(0)));
}

const countryName = cc => world[cc]?.n ?? (cc === '??' ? 'Pays inconnu' : cc.toUpperCase());
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const clone = value => JSON.parse(JSON.stringify(value));

function bytes(n) {
    const units = ['o', 'ko', 'Mo', 'Go', 'To'];
    let i = 0;
    while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
    return `${n.toLocaleString('fr-FR', {maximumFractionDigits: n < 10 && i ? 1 : 0})} ${units[i]}`;
}

function duration(seconds) {
    const minutes = Math.floor(seconds / 60);
    const rest = seconds % 60;
    return minutes ? `${minutes} min${rest ? ` ${rest} s` : ''}` : `${rest} s`;
}

let toastTimer = null;
function toast(message, kind = 'info') {
    const el = $('toast');
    el.textContent = message;
    el.dataset.kind = kind;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 6000);
}

function notice(message) {
    $('notice').textContent = message ?? '';
    $('notice').hidden = !message;
}

async function api(method, path, body) {
    const response = await fetch(path, {
        method,
        headers: {'X-Torall-Token': token, ...(body ? {'Content-Type': 'application/json'} : {})},
        body: body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 403) {
        stopped = true;
        throw new Error('Session expirée : rouvrez les réglages depuis le menu torall.');
    }
    return {status: response.status, data: await response.json()};
}

// --- carte ---

function buildMap() {
    const map = $('map');
    setView(WORLD);
    const land = svg('g', {id: 'land'});
    for (const [cc, country] of Object.entries(world)) {
        if (!country.d) continue;
        const shape = svg('path', {d: country.d, class: 'country', 'data-cc': cc, tabindex: '0', role: 'button'});
        shape.append(svg('title'));
        shape.addEventListener('click', () => toggleExitCountry(cc));
        shape.addEventListener('keydown', event => {
            if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggleExitCountry(cc); }
        });
        land.append(shape);
    }
    map.append(land, svg('g', {id: 'route'}));
}

function paintCountries() {
    for (const shape of document.querySelectorAll('.country')) {
        const cc = shape.dataset.cc;
        shape.classList.toggle('chosen', draft.exit_countries.includes(cc));
        shape.classList.toggle('avoided', draft.exclude_countries.includes(cc));
        const count = exitCounts ? ` — ${exitCounts[cc] ?? 0} relais de sortie` : '';
        shape.firstChild.textContent = countryName(cc) + count;
        shape.setAttribute('aria-pressed', String(draft.exit_countries.includes(cc)));
    }
}

function toggleExitCountry(cc) {
    const chosen = draft.exit_countries;
    if (chosen.includes(cc)) {
        draft.exit_countries = chosen.filter(c => c !== cc);
    } else {
        if (exitCounts && !exitCounts[cc]) {
            toast(`Aucun relais de sortie en ${countryName(cc)} : ce pays ne peut pas être choisi.`, 'error');
            return;
        }
        draft.exit_countries = [...chosen, cc].sort();
        draft.exclude_countries = draft.exclude_countries.filter(c => c !== cc);
    }
    refreshAll();
}

function setView(view) {
    $('map').setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
}

// Cadre la carte sur le circuit : trois relais européens seraient invisibles à
// l'échelle du monde.
function fitView(points) {
    const xs = points.map(p => p[0]);
    const ys = points.map(p => p[1]);
    const ratio = WORLD.h / WORLD.w;
    const spanX = Math.max(...xs) - Math.min(...xs);
    const spanY = Math.max(...ys) - Math.min(...ys);
    const w = Math.min(WORLD.w, Math.max(240, spanX * 1.5 + 80, (spanY * 1.5 + 50) / ratio));
    const h = w * ratio;
    const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
    return {
        x: clamp((Math.max(...xs) + Math.min(...xs)) / 2 - w / 2, WORLD.x, WORLD.x + WORLD.w - w),
        y: clamp((Math.max(...ys) + Math.min(...ys)) / 2 - h / 2, WORLD.y, WORLD.y + WORLD.h - h),
        w, h,
    };
}

let drawnRoute = '';
function drawRoute(circuit) {
    // Rien à refaire si le circuit affiché n'a pas changé : redessiner à chaque
    // rafraîchissement relancerait l'animation du tracé.
    const key = circuit ? `${wholeWorld}/${circuit.id}/${circuit.path.map(hop => hop.fp).join()}` : '';
    if (key === drawnRoute && key) return;
    drawnRoute = key;
    const route = $('route');
    route.replaceChildren();
    $('btn-zoom').hidden = !circuit;
    if (!circuit) { setView(WORLD); return; }
    const used = [];
    const points = circuit.path.map(hop => {
        const center = world[hop.cc]?.c;
        if (!center) return null;
        // Deux relais du même pays : on décale le second pour le distinguer.
        const twins = used.filter(c => c === hop.cc).length;
        used.push(hop.cc);
        return [center[0] + twins * 3.5, center[1] - twins * 2];
    });
    const located = points.filter(Boolean);
    const view = wholeWorld || !located.length ? WORLD : fitView(located);
    setView(view);
    const scale = view.w / WORLD.w;   // les repères gardent la même taille à l'écran
    $('btn-zoom').textContent = wholeWorld ? 'Recentrer sur le circuit' : 'Voir le monde entier';
    const roleOf = index => ROLES[Math.min(index, ROLES.length - 1)].id;
    for (let i = 1; i < points.length; i++) {
        const [a, b] = [points[i - 1], points[i]];
        if (!a || !b) continue;
        const lift = Math.hypot(b[0] - a[0], b[1] - a[1]) * 0.22;
        const d = `M${a[0]},${a[1]} Q${(a[0] + b[0]) / 2},${(a[1] + b[1]) / 2 - lift} ${b[0]},${b[1]}`;
        route.append(svg('path', {d, class: `leg pulse c-${roleOf(i)}`}));
    }
    points.forEach((point, index) => {
        if (!point) return;
        route.append(svg('circle', {cx: point[0], cy: point[1], r: 7 * scale, class: `hop-dot f-${roleOf(index)}`}));
        const label = svg('text', {x: point[0], y: point[1], class: 'hop-num'});
        label.style.fontSize = `${8 * scale}px`;
        label.textContent = String(index + 1);
        route.append(label);
    });
}

// --- itinéraire ---

function stop(role, place, detail, knows, cls = '') {
    return h('li', {class: cls},
        h('div', {class: 'stop-role'}, role),
        h('div', {class: 'stop-place'}, place),
        detail ? h('div', {class: 'stop-detail'}, detail) : null,
        h('div', {class: 'stop-knows'}, knows));
}

function drawItinerary(circuit) {
    const list = $('itinerary');
    if (!circuit) {
        list.replaceChildren(stop('Aucun circuit à afficher', '—', '',
            state.running ? 'Tor construit ses circuits, patientez quelques secondes.'
                : 'Le routage est inactif : vos données partent directement sur Internet.'));
        return;
    }
    const items = [stop('Vous', 'Votre machine', '', 'Vos données partent chiffrées trois fois, une couche par relais.')];
    circuit.path.forEach((hop, index) => {
        const role = ROLES[Math.min(index, ROLES.length - 1)];
        const last = index === circuit.path.length - 1;
        const name = circuit.internal && last && index > 0 ? 'Dernier relais' : role.name;
        items.push(stop(`${index + 1}. ${name}`, `${flag(hop.cc)} ${countryName(hop.cc)}`,
            `${hop.nick || 'relais sans nom'} — ${hop.ip || 'adresse inconnue'}`, role.knows, `s-${role.id}`));
    });
    const exit = circuit.path.at(-1);
    if (circuit.internal) {
        items.push(stop('Service Tor', 'Circuit interne', '',
            'Ce circuit sert à Tor lui-même (annuaire, services .onion) : il ne transporte pas vos sites.'));
    } else {
        const targets = circuit.targets.length ? circuit.targets.slice(0, 4).join(', ') : 'Aucune connexion en cours';
        items.push(stop('Internet', targets, `Les sites vous voient venir de ${exit.ip || 'l\'adresse de sortie'}`,
            'Préférez HTTPS : sans lui, le relais de sortie peut lire ce que vous échangez.'));
    }
    list.replaceChildren(...items);
}

// --- circuits ---

function pickCircuit(circuits) {
    return circuits.find(c => c.id === selectedCircuit)
        ?? circuits.find(c => !c.internal && c.targets.length)
        ?? circuits.find(c => !c.internal && c.path.length >= 3)
        ?? circuits[0] ?? null;
}

function drawCircuits(circuits, current) {
    // Les circuits de service de Tor n'intéressent que par leur nombre.
    const shown = circuits.filter(c => !c.internal || c === current)
        .sort((a, b) => b.targets.length - a.targets.length);
    const hidden = circuits.length - shown.length;
    const items = shown.map(circuit => {
        const hops = circuit.path.map(hop => `${flag(hop.cc)} ${hop.cc === '??' ? '?' : hop.cc.toUpperCase()}`).join('  ›  ');
        const detail = circuit.internal ? 'Circuit interne à Tor'
            : circuit.targets.length ? circuit.targets.join(', ') : 'En réserve, pas encore utilisé';
        return h('li', {}, h('button', {
            type: 'button',
            'aria-pressed': String(circuit === current),
            onclick: () => { selectedCircuit = circuit.id; render(); },
        }, h('div', {class: 'hops'}, hops), h('div', {class: 'targets'}, detail)));
    });
    if (hidden)
        items.push(h('li', {class: 'muted small'}, `+ ${hidden} circuit${hidden > 1 ? 's' : ''} de service, utilisé${hidden > 1 ? 's' : ''} par Tor lui-même (annuaire, .onion).`));
    $('circuits').replaceChildren(...(items.length ? items
        : [h('li', {class: 'muted'}, state.running ? 'Aucun circuit pour l\'instant.' : 'Routage inactif.')]));
}

// --- trafic ---

function drawTraffic() {
    if (!state.running) {
        $('rate-down').textContent = $('rate-up').textContent = '—';
        $('total-down').textContent = $('total-up').textContent = '';
        lastSample = null;
        return;
    }
    const now = performance.now();
    const {read, written} = state.traffic;
    if (lastSample && read >= lastSample.read) {
        const seconds = (now - lastSample.at) / 1000;
        const down = (read - lastSample.read) / seconds;
        const up = (written - lastSample.written) / seconds;
        rates.down.push(down);
        rates.up.push(up);
        if (rates.down.length > 60) { rates.down.shift(); rates.up.shift(); }
        $('rate-down').textContent = `${bytes(down)}/s`;
        $('rate-up').textContent = `${bytes(up)}/s`;
    }
    lastSample = {read, written, at: now};
    $('total-down').textContent = `(${bytes(read)} depuis le démarrage)`;
    $('total-up').textContent = `(${bytes(written)})`;
    const peak = Math.max(1, ...rates.down, ...rates.up);
    const line = (values, cls) => {
        const points = values.map((v, i) => `${i * 4},${46 - v / peak * 44}`).join(' ');
        return svg('polyline', {points, class: cls});
    };
    $('spark').replaceChildren(line(rates.down, 'down'), line(rates.up, 'up'));
}

// --- réglages ---

function buildSettings() {
    const form = $('settings-form');
    for (const group of schema.groups) {
        const section = h('section', {class: 'group'}, h('h3', {}, group.title), h('p', {}, group.intro));
        for (const entry of schema.settings.filter(s => s.group === group.id))
            section.append(buildSetting(entry));
        form.append(section);
    }
}

function buildSetting(entry) {
    const id = `set-${entry.key}`;
    const head = h('div', {class: 'setting-head'});
    const box = h('div', {class: 'setting', id: `box-${entry.key}`}, head);
    const label = h('label', {class: 'setting-label', for: id}, entry.label);
    head.append(label);
    const update = value => { draft[entry.key] = value; refreshAll(); };

    if (entry.type === 'bool') {
        const input = h('input', {type: 'checkbox', id, onchange: e => update(e.target.checked)});
        const text = h('span', {class: 'state'});
        head.append(h('span', {class: 'switch'}, input, h('span', {class: 'track'}), text));
        refreshers.push(() => { input.checked = draft[entry.key]; text.textContent = draft[entry.key] ? 'Oui' : 'Non'; });
    } else if (entry.type === 'int') {
        const output = h('output', {for: id});
        const input = h('input', {type: 'range', id, min: entry.min, max: entry.max, step: entry.step,
            oninput: e => update(Number(e.target.value))});
        head.append(h('span', {class: 'range'}, input, output));
        refreshers.push(() => { input.value = draft[entry.key]; output.textContent = duration(draft[entry.key]); });
    } else if (entry.type === 'choice') {
        const select = h('select', {id, onchange: e => update(e.target.value)},
            ...entry.choices.map(choice => h('option', {value: choice.value}, choice.label)));
        head.append(select);
        refreshers.push(() => { select.value = draft[entry.key]; });
    } else {
        label.removeAttribute('for');
        box.append(buildCountryPicker(entry, id, update));
    }

    box.append(
        h('p', {class: 'setting-help'}, entry.help),
        h('p', {class: 'setting-caution'}, `À savoir : ${entry.caution}`),
        h('p', {class: 'setting-option'}, 'Option pilotée : ', h('code', {}, entry.option)));
    refreshers.push(() => box.classList.toggle('changed', !same(draft[entry.key], saved[entry.key])));
    return box;
}

function buildCountryPicker(entry, id, update) {
    const chips = h('div', {class: 'chips'});
    const list = h('ul', {});
    const filter = h('input', {type: 'search', id, placeholder: 'Rechercher un pays…',
        'aria-label': `Rechercher un pays pour « ${entry.label} »`, oninput: () => drawList()});
    const isExit = entry.key === 'exit_countries';

    function drawList() {
        const needle = filter.value.trim().toLowerCase();
        const codes = Object.keys(world)
            .filter(cc => !draft[entry.key].includes(cc))
            .filter(cc => !needle || world[cc].n.toLowerCase().includes(needle) || cc === needle)
            .sort((a, b) => (isExit && exitCounts ? (exitCounts[b] ?? 0) - (exitCounts[a] ?? 0) : 0)
                || world[a].n.localeCompare(world[b].n, 'fr'));
        list.replaceChildren(...codes.slice(0, 80).map(cc => {
            const count = exitCounts?.[cc] ?? 0;
            const unusable = isExit && exitCounts && !count;
            return h('li', {}, h('button', {type: 'button', disabled: unusable,
                onclick: () => { update([...draft[entry.key], cc].sort()); filter.focus(); }},
            h('span', {}, `${flag(cc)} ${world[cc].n}`),
            isExit && exitCounts ? h('span', {class: 'count'}, count ? `${count} relais de sortie` : 'aucun relais de sortie') : null));
        }));
    }

    refreshers.push(() => {
        const values = draft[entry.key];
        chips.replaceChildren(...(values.length ? values.map(cc => h('span', {class: 'chip'},
            `${flag(cc)} ${countryName(cc)}`,
            h('button', {type: 'button', 'aria-label': `Retirer ${countryName(cc)}`,
                onclick: () => update(values.filter(c => c !== cc))}, '×')))
            : [h('span', {class: 'empty'}, 'Aucun pays : pas de restriction.')]));
        drawList();
    });
    return h('div', {}, chips,
        h('details', {class: 'picker'}, h('summary', {}, 'Ajouter un pays'), filter, list));
}

function refreshAll() {
    for (const refresh of refreshers) refresh();
    paintCountries();
    $('applybar').hidden = same(draft, saved);
}

async function applySettings() {
    $('btn-apply').disabled = true;
    try {
        const {status, data} = await api('PUT', '/api/settings', draft);
        if (data.settings) { saved = data.settings; draft = clone(saved); }
        if (status === 200) {
            toast(data.applied === 'now'
                ? 'Réglages appliqués. Les nouvelles connexions les utilisent déjà.'
                : 'Réglages enregistrés. Ils s\'appliqueront à la prochaine activation du routage.');
        } else {
            toast(data.error ?? 'Les réglages n\'ont pas pu être enregistrés.', 'error');
        }
    } catch (error) {
        toast(error.message, 'error');
    }
    $('btn-apply').disabled = false;
    refreshAll();
}

// --- actions ---

async function newIdentity() {
    try {
        const {status, data} = await api('POST', '/api/identity');
        toast(status === 200
            ? 'Nouvelle identité demandée : vos prochaines connexions passeront par d\'autres circuits.'
            : data.error ?? 'Tor n\'a pas répondu.', status === 200 ? 'info' : 'error');
        selectedCircuit = null;
    } catch (error) {
        toast(error.message, 'error');
    }
}

async function checkConnection() {
    $('btn-check').disabled = true;
    toast('Vérification en cours…');
    try {
        const {data} = await api('GET', '/api/check');
        if (!data.ok) toast('Vérification impossible : check.torproject.org ne répond pas.', 'error');
        else if (data.is_tor) toast(`Internet vous voit arriver par Tor, depuis ${data.ip}.`);
        else toast(`Attention : Internet voit votre adresse directe, ${data.ip}. Le routage n'est pas actif.`, 'error');
    } catch (error) {
        toast(error.message, 'error');
    }
    $('btn-check').disabled = false;
}

// --- vitesse du chemin ---

const ms = value => `${value.toLocaleString('fr-FR')} ms`;

function speedMessage(speed) {
    const {trials, outcome} = speed;
    const first = trials[0]?.ms;
    const last = trials.at(-1)?.ms;
    if (speed.running) {
        if (speed.mode === 'test') return ['Mesure en cours…'];
        return [`Recherche en cours : ${trials.length} chemin${trials.length > 1 ? 's' : ''} mesuré${trials.length > 1 ? 's' : ''}, ${speed.limit + 1} au plus.`];
    }
    if (outcome === 'measured') return [`Votre chemin répond en ${ms(last)}.`];
    if (outcome === 'faster') return [`Chemin plus rapide trouvé : ${ms(last)}, contre ${ms(first)} au départ.`, 'good'];
    if (outcome === 'not_faster')
        return [`Pas de chemin plus rapide en ${trials.length - 1} essais : le chemin actuel répond en ${ms(last)}, contre ${ms(first)} au départ. Relancez la recherche pour retenter.`];
    if (outcome === 'stopped') return [`Recherche arrêtée. Le chemin actuel répond en ${ms(last)}.`];
    if (outcome === 'failed') return [speed.error ?? 'La mesure a échoué.', 'error'];
    return [''];
}

let speedWasRunning = false;
function drawSpeed(ready) {
    const speed = state.speed ?? {running: false, trials: []};
    const isolated = saved.isolate_destinations;
    $('btn-speed-test').disabled = !ready || speed.running;
    $('btn-speed-search').disabled = !ready || speed.running || isolated;
    $('btn-speed-stop').hidden = !(speed.running && speed.mode === 'search');

    let [message, kind] = speedMessage(speed);
    if (!message && !ready) message = 'Activez le routage pour mesurer un chemin.';
    else if (!message && isolated)
        message = 'Recherche indisponible avec « Une adresse IP par destination » : chaque site a alors son propre chemin.';
    $('speed-status').textContent = message;
    $('speed-status').dataset.kind = kind ?? '';

    const slowest = Math.max(1, ...speed.trials.map(trial => trial.ms));
    const items = speed.trials.map((trial, index) => {
        const current = index === speed.trials.length - 1;
        const route = trial.path.length
            ? trial.path.map(hop => `${flag(hop.cc)} ${countryName(hop.cc)}`).join('  ›  ')
            : 'Relais inconnus';
        const bar = h('div', {class: 'trial-bar'});
        bar.style.width = `${trial.ms / slowest * 100}%`;
        return h('li', {class: current ? 'current' : ''},
            h('div', {class: 'trial-name'}, (index ? `Essai ${index}` : speed.mode === 'search' ? 'Départ' : 'Mesure')
                + (current && speed.mode === 'search' ? ' — chemin actuel' : '')),
            h('div', {class: 'trial-ms'}, ms(trial.ms)),
            h('div', {class: 'trial-route'}, `${route}${trial.ip ? ` — sortie ${trial.ip}` : ''}`),
            bar);
    });
    $('speed-trials').replaceChildren(...(items.length ? items
        : [h('li', {class: 'empty'}, 'Aucune mesure pour l\'instant.')]));

    // La recherche vient de finir : la carte montre le chemin retenu.
    if (speedWasRunning && !speed.running && speed.trials.length) {
        selectedCircuit = speed.trials.at(-1).circuit;
        speedWasRunning = false;
        render();
        return;
    }
    speedWasRunning = speed.running;
}

async function startSpeed(mode) {
    try {
        const {status, data} = await api('POST', '/api/speed', {mode});
        if (status !== 202) { toast(data.error ?? 'La mesure n\'a pas pu démarrer.', 'error'); return; }
        state.speed = {running: true, mode, trials: [], limit: state.speed?.limit ?? 6};
        render();
    } catch (error) {
        toast(error.message, 'error');
    }
}

async function stopSpeed() {
    try {
        await api('POST', '/api/speed/stop');
        toast('La recherche s\'arrête après la mesure en cours.');
    } catch (error) {
        toast(error.message, 'error');
    }
}

// --- boucle ---

function render() {
    const running = state.running;
    const ready = running && state.bootstrap >= 100;
    const status = $('status');
    status.dataset.state = ready ? 'on' : running ? 'starting' : 'off';
    status.textContent = ready ? 'Routage actif : tout passe par Tor'
        : running ? `Tor démarre (${state.bootstrap} %)` : 'Routage inactif';
    $('btn-identity').disabled = !ready;
    $('btn-check').disabled = false;
    notice(running ? null
        : 'Le routage est inactif. Activez « Router via Tor » depuis l\'icône torall de la barre supérieure. '
        + 'Vous pouvez déjà préparer vos réglages : ils s\'appliqueront à l\'activation.');

    const circuits = running ? state.circuits : [];
    const current = pickCircuit(circuits);
    $('journey-sub').textContent = current
        ? `Circuit n° ${current.id}, ${current.path.length} relais`
        : '';
    drawRoute(current);
    drawItinerary(current);
    drawCircuits(circuits, current);
    drawTraffic();
    drawSpeed(ready);
    $('versions').textContent = [
        state.ui_version ? `torall ${state.ui_version}` : null,
        state.tor_version ? `Tor ${state.tor_version}` : null,
    ].filter(Boolean).join(', ');
}

async function poll() {
    if (stopped) return;
    try {
        const {data} = await api('GET', '/api/state');
        state = data;
        const pristine = same(draft, saved);
        saved = data.settings;
        if (pristine) draft = clone(saved);
        render();
        refreshAll();
        if (data.running && !exitCounts) loadExitCounts();
    } catch (error) {
        notice(stopped ? error.message
            : 'L\'interface ne répond plus (elle s\'arrête seule après quelques minutes d\'inactivité). '
            + 'Rouvrez les réglages depuis le menu torall.');
    }
    setTimeout(poll, POLL_MS);
}

let countsPending = false;
async function loadExitCounts() {
    if (countsPending) return;
    countsPending = true;
    try {
        const {data} = await api('GET', '/api/countries');
        if (data.ready && data.counts) { exitCounts = data.counts; refreshAll(); }
    } catch { /* nouvel essai au prochain passage */ }
    countsPending = false;
}

async function start() {
    const match = /token=([\w-]+)/.exec(location.hash);
    if (match) {
        sessionStorage.setItem('torall-token', match[1]);
        window.history.replaceState(null, '', location.pathname);
    }
    token = sessionStorage.getItem('torall-token') ?? '';
    if (!token) {
        notice('Cette page s\'ouvre depuis le menu torall de la barre supérieure (« Réglages de Tor… »).');
        $('status').textContent = 'Accès non autorisé';
        return;
    }
    try {
        world = (await (await fetch('/world.json')).json()).countries;
        schema = (await api('GET', '/api/schema')).data;
        state = (await api('GET', '/api/state')).data;
    } catch (error) {
        notice(error.message);
        return;
    }
    saved = state.settings;
    draft = clone(saved);
    buildMap();
    buildSettings();
    $('btn-identity').addEventListener('click', newIdentity);
    $('btn-check').addEventListener('click', checkConnection);
    $('btn-apply').addEventListener('click', applySettings);
    $('btn-reset').addEventListener('click', () => { draft = clone(saved); refreshAll(); });
    $('btn-speed-test').addEventListener('click', () => startSpeed('test'));
    $('btn-speed-search').addEventListener('click', () => startSpeed('search'));
    $('btn-speed-stop').addEventListener('click', stopSpeed);
    $('btn-zoom').addEventListener('click', () => { wholeWorld = !wholeWorld; render(); });
    render();
    refreshAll();
    setTimeout(poll, POLL_MS);
}

start();
