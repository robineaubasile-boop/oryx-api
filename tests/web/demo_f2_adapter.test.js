// J2-B — adaptateur de la démonstration isolée F2 (tests/demo_f2/web/
// f2-adapter.js) chargé, comme sur la page /demo-f2/, AVANT le script
// inchangé de web-v2/index.html. Le backend est ici un faux F2 en mémoire :
// ces tests vérifient la TRADUCTION côté navigateur (aucune route historique
// appelée, aucun repli, contrats F2 respectés). Le parcours de bout en bout
// contre le vrai backend F2 est vérifié par tests/demo_f2/smoke.py et, en
// navigateur réel, par tests/demo_f2/web/browser_check.js.
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM, VirtualConsole } = require('jsdom');

const WEB_V2 = fs.readFileSync(path.join(__dirname, '../../web-v2/index.html'), 'utf8');
const ADAPTER = fs.readFileSync(path.join(__dirname, '../demo_f2/web/f2-adapter.js'), 'utf8');
// Même ordre que tests/demo_f2/frontend.py : adaptateur, puis script web-v2.
assert.strictEqual(WEB_V2.split('<script>').length, 2);
const PAGE = WEB_V2.replace('<script>', `<script>${ADAPTER}</script>\n<script>`);

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const LEGACY_USER = 'legacy-local-user';
const GENERATION = 'gen-test-1';
const CSRF = 'csrf-test-token';
const TURN_KEYS = ['conversation_key', 'client_turn_id', 'ticker_input', 'question', 'context', 'last_method_id'];

async function waitFor(fn, tries = 400) {
	for (let i = 0; i < tries; i++) {
		const result = fn();
		if (result) return result;
		await new Promise(r => setTimeout(r, 5));
	}
	return null;
}
const settle = (ms = 60) => new Promise(r => setTimeout(r, ms));

function jsonResponse(status, body) {
	return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

// Faux backend F2 : enregistre chaque requête réseau (chemin, méthode,
// en-têtes, corps) et répond selon le contrat. `script` permet d'injecter
// des réponses ponctuelles (202, échec réseau...).
function fakeF2(script = {}) {
	const calls = [];
	const state = {
		level: 'debutant', levelRevision: '0',
		positions: [{ position_id: '7', position_revision: '3', ticker: 'ORXA.PA', quantity: '10', purchase_price: '80.5',
			target_percent: null, envelope: 'PEA', data_status: 'valid', numeric_encoding: 'binary64-decimal-v1', validation_issues: [] }],
		turnAttempts: 0, nextPositionId: 8,
	};
	async function handle(url, init = {}) {
		const call = { path: url, method: (init.method || 'GET').toUpperCase(), headers: { ...(init.headers || {}) },
			body: init.body ? JSON.parse(init.body) : null, credentials: init.credentials };
		calls.push(call);
		const custom = script[`${call.method} ${call.path}`];
		if (custom) {
			const out = custom(call, state);
			if (out !== undefined) return out;
		}
		const p = call.path;
		if (p === '/api/auth/f2/csrf/bootstrap') return jsonResponse(200, { csrf_token: CSRF });
		if (p === '/api/auth/f2/session/resolve') return jsonResponse(200, { status: 'active', generation_id: call.body.generation_id });
		if (p === '/api/auth/f2/logout') return jsonResponse(200, { status: 'logged_out' });
		if (p === '/api/v2/me') return jsonResponse(200, { level: state.level, level_revision: state.levelRevision, user_id: 'srv-user' });
		if (p === '/api/v2/me/level') {
			if (call.body.expected_revision !== state.levelRevision) return jsonResponse(409, { error: 'revision_conflict' });
			state.level = call.body.level;
			state.levelRevision = String(Number(state.levelRevision) + 1);
			return jsonResponse(200, { level: state.level, level_revision: state.levelRevision, user_id: 'srv-user' });
		}
		if (p === '/api/v2/me/portfolio' && call.method === 'GET') return jsonResponse(200, { positions: state.positions });
		if (p === '/api/v2/me/portfolio' && call.method === 'POST') {
			const position = { ...call.body, position_id: String(state.nextPositionId++), position_revision: '0', data_status: 'valid',
				numeric_encoding: 'binary64-decimal-v1', validation_issues: [] };
			state.positions.push(position);
			return jsonResponse(201, { operation_id: call.headers['X-Oryx-Operation-Id'], operation_type: 'create', outcome: 'created',
				position, position_id: position.position_id });
		}
		const one = /^\/api\/v2\/me\/portfolio\/(\d+)$/.exec(p);
		if (one) {
			const position = state.positions.find(x => x.position_id === one[1]);
			if (call.method === 'PUT') {
				Object.assign(position, call.body, { position_revision: String(Number(position.position_revision) + 1) });
				return jsonResponse(200, { operation_id: call.headers['X-Oryx-Operation-Id'], operation_type: 'replace', outcome: 'replaced',
					position, position_id: position.position_id });
			}
			state.positions = state.positions.filter(x => x !== position);
			return jsonResponse(200, { operation_id: call.headers['X-Oryx-Operation-Id'], operation_type: 'delete', outcome: 'deleted' });
		}
		if (p === '/api/v2/me/decryptage/turns') {
			state.turnAttempts++;
			if (state.turnAttempts === 1) return jsonResponse(202, { status: 'accepted' });
			return jsonResponse(200, { assistant_turn_id: '9d0c3b8e-2f6a-4c1e-8b7a-5e4d3c2b1a00', delivery_status: 'pending',
				reservation_id: 'resv-0001', payload: { success: true, ticker: 'ORXA.PA', name: 'Orexia Systemes SA', price: null,
					currency: 'EUR', analysis: 'Réponse simulée sur le business.', disclaimer: 'Démonstration.', method_used: 'construction_these' } });
		}
		if (p === '/api/v2/me/decryptage/ack') return jsonResponse(200, { assistant_turn_id: call.body.assistant_turn_id, delivery_status: 'delivered' });
		if (p === '/api/v2/me/analysis-overview') {
			return jsonResponse(200, { next_cursor: null, entries: [{ analysis_session_id: 's1', ticker: 'ORXA.PA', current_step: 'swot_final',
				state: 'completed', latest_thesis_id: 'th-1', updated_at: '2026-12-01T10:00:00Z', diagnostics: [] }] });
		}
		if (p === '/api/v2/me/theses/th-1') {
			return jsonResponse(200, { thesis_id: 'th-1', ticker: 'ORXA.PA', thesis_text: 'Thèse fictive Orexia.', created_at: '2026-12-01T10:00:00Z' });
		}
		return jsonResponse(404, { error: 'not_found' });
	}
	return { calls, state, handle };
}

function mount({ generation = GENERATION, script = {}, hash = '' } = {}) {
	const backend = fakeF2(script);
	const virtualConsole = new VirtualConsole();  // navigation (reload) non implémentée par jsdom
	const dom = new JSDOM(PAGE, {
		url: 'http://localhost/demo-f2/' + hash,
		runScripts: 'dangerously',
		pretendToBeVisual: true,
		virtualConsole,
		beforeParse(window) {
			window.Response = Response;
			window.fetch = (input, init) => backend.handle(String(input), init);
			window.localStorage.setItem('oryx_user_id', LEGACY_USER);
			window.localStorage.setItem('oryx_v2_portfolio', JSON.stringify([{ id: 99, ticker: 'OLD', quantite: 1, prixAchat: 600 }]));
			if (generation) window.localStorage.setItem('oryx_demo_f2_generation_id', generation);
		},
	});
	const { window } = dom;
	return { dom, window, document: window.document, backend, calls: backend.calls, demo: () => window.__oryxDemoF2 };
}

function assertOnlyF2(calls) {
	for (const call of calls) {
		assert.ok(call.path.startsWith('/api/auth/f2/') || call.path.startsWith('/api/v2/'), `route hors F2 : ${call.method} ${call.path}`);
		assert.strictEqual(call.credentials, 'same-origin');
		if (call.path.startsWith('/api/v2/')) assert.strictEqual(call.headers['X-Oryx-Generation-Id'], GENERATION);
		if (call.method !== 'GET') assert.strictEqual(call.headers['X-Oryx-CSRF'], CSRF, `CSRF absent : ${call.method} ${call.path}`);
		// Aucun identifiant client : le principal est celui de la session F2.
		const raw = call.path + JSON.stringify(call.body || {});
		assert.ok(!raw.includes(LEGACY_USER));
		assert.ok(!(call.body && 'user_id' in call.body));
	}
}

test('sans session : panneau de connexion, aucune requête réseau, aucun appel historique émis', async () => {
	const t = mount({ generation: null });
	await settle(150);
	const panel = t.document.getElementById('oryx-demo-f2-auth');
	assert.strictEqual(panel.dataset.mode, 'login');
	assert.ok(panel.classList.contains('visible'));
	assert.strictEqual(t.calls.length, 0);
	assert.strictEqual(t.demo().refused.length, 0);
	assert.strictEqual(t.demo().isReady(), false);
	// Le cache local historique du portefeuille est écarté : F2 seule source.
	assert.strictEqual(t.window.localStorage.getItem('oryx_v2_portfolio'), null);
});

test("jeton d'invitation du fragment : prérempli, retiré de l'URL, jamais envoyé en URL", async () => {
	const t = mount({ generation: null, hash: '#invitation=tok_ABCdef-123' });
	await settle();
	const input = t.document.querySelector('#oryx-demo-f2-invitation input[name=token]');
	assert.strictEqual(input.type, 'password');
	assert.strictEqual(input.value, 'tok_ABCdef-123');
	assert.strictEqual(t.window.location.hash, '');
	t.document.querySelector('#oryx-demo-f2-invitation button').click();
	await waitFor(() => t.calls.some(c => c.path === '/api/auth/f2/invitation/begin'));
	const begin = t.calls.find(c => c.path === '/api/auth/f2/invitation/begin');
	assert.deepStrictEqual(begin.body, { token: 'tok_ABCdef-123' });
	assert.strictEqual(input.value, '');  // champ vidé après envoi
	assert.ok(t.calls.every(c => !c.path.includes('tok_')));
	assert.ok(!JSON.stringify({ ...t.window.localStorage, ...t.window.sessionStorage }).includes('tok_ABCdef-123'));
});

test('reprise de session : résolution puis profil, puis état utilisateur via F2 uniquement', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await waitFor(() => t.document.querySelector('.position-card'));
	await settle();
	const paths = t.calls.map(c => `${c.method} ${c.path}`);
	assert.deepStrictEqual(paths.slice(0, 3), ['GET /api/auth/f2/csrf/bootstrap', 'POST /api/auth/f2/session/resolve', 'GET /api/v2/me']);
	assert.deepStrictEqual(t.calls[1].body, { generation_id: GENERATION });
	assert.ok(paths.includes('GET /api/v2/me/portfolio'));
	assertOnlyF2(t.calls);
	// Portefeuille affiché = F2 (la position locale historique « OLD » a disparu).
	const cards = [...t.document.querySelectorAll('.position-card .position-card-ticker')].map(n => n.textContent);
	assert.ok(cards.length === 1 && cards[0].startsWith('ORXA.PA'));
	assert.ok(t.document.getElementById('oryx-demo-f2-bar').classList.contains('visible'));
	// Seul refus local : le taux de change demandé par l'affichage du
	// portefeuille (aucune route F2 de change ; aucune requête émise).
	assert.deepStrictEqual([...new Set(t.demo().refused.map(r => `${r.method} ${r.path}`))], ['GET /web-v2/fx-rate']);
});

test('Décrypter : 202 -> renvoi de la même intention, corps F2 exact, ACK par reservation_id', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	t.document.getElementById('ticker-decrypter').value = 'ORXA.PA';
	t.document.getElementById('input-decrypter').value = 'Que fait Orexia ?';
	t.document.getElementById('send-decrypter').click();
	await waitFor(() => t.calls.some(c => c.path === '/api/v2/me/decryptage/ack'), 800);
	const turns = t.calls.filter(c => c.path === '/api/v2/me/decryptage/turns');
	assert.strictEqual(turns.length, 2);
	assert.deepStrictEqual(turns[0].body, turns[1].body);
	assert.deepStrictEqual(Object.keys(turns[0].body), TURN_KEYS);
	assert.match(turns[0].body.client_turn_id, UUID_RE);
	assert.match(turns[0].body.conversation_key, UUID_RE);
	assert.strictEqual(turns[0].body.ticker_input, 'ORXA.PA');
	assert.strictEqual(turns[0].body.question, 'Que fait Orexia ?');
	const ack = t.calls.find(c => c.path === '/api/v2/me/decryptage/ack');
	assert.deepStrictEqual(ack.body, { reservation_id: 'resv-0001', conversation_key: turns[0].body.conversation_key,
		assistant_turn_id: '9d0c3b8e-2f6a-4c1e-8b7a-5e4d3c2b1a00' });
	await waitFor(() => !t.window.localStorage.getItem('oryx_demo_f2_reservations'));
	assert.strictEqual(t.window.localStorage.getItem('oryx_demo_f2_reservations'), null);
	assert.ok(t.document.querySelector('#msgs-decrypter .msg.assistant').textContent.includes('Réponse simulée'));
	assertOnlyF2(t.calls);
});

test('Décrypter : entreprise non identifiée par F2 -> message, aucun repli', async () => {
	const t = mount({ script: { 'POST /api/v2/me/decryptage/turns': () => jsonResponse(422, { error: 'instrument_unavailable' }) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	t.document.getElementById('ticker-decrypter').value = 'ZZZZ';
	t.document.getElementById('input-decrypter').value = 'Et celle-ci ?';
	t.document.getElementById('send-decrypter').click();
	await waitFor(() => t.document.querySelector('#msgs-decrypter .msg.assistant, #msgs-decrypter .msg.system'));
	await settle();
	assert.strictEqual(t.calls.filter(c => c.path === '/api/v2/me/decryptage/turns').length, 1);
	assert.ok(!t.calls.some(c => c.path === '/api/v2/me/decryptage/ack'));
	assertOnlyF2(t.calls);
});

test('portefeuille : Operation-Id réutilisé après échec réseau, Expected-Revision sur PUT et DELETE', async () => {
	let failed = false;
	const t = mount({ script: { 'POST /api/v2/me/portfolio': () => {
		if (!failed) { failed = true; return Promise.reject(new TypeError('network')); }
		return undefined;
	} } });
	await waitFor(() => t.demo() && t.demo().isReady());
	const created = await t.window.fetch(`/api/user/${LEGACY_USER}/portfolio`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ ticker: 'VELU.PA', quantity: 5, purchase_price: 12.25, target_percent: null, envelope: 'CTO' }) });
	assert.strictEqual(created.status, 201);
	const posts = t.calls.filter(c => c.path === '/api/v2/me/portfolio' && c.method === 'POST');
	assert.strictEqual(posts.length, 2);
	assert.match(posts[0].headers['X-Oryx-Operation-Id'], UUID_RE);
	assert.strictEqual(posts[0].headers['X-Oryx-Operation-Id'], posts[1].headers['X-Oryx-Operation-Id']);
	assert.deepStrictEqual(posts[1].body, { ticker: 'VELU.PA', quantity: '5', purchase_price: '12.25', target_percent: null, envelope: 'CTO' });

	await t.window.fetch(`/api/user/${LEGACY_USER}/portfolio/7`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ ticker: 'ORXA.PA', quantity: 12, purchase_price: 80.5, target_percent: 20, envelope: 'PEA' }) });
	const put = t.calls.find(c => c.method === 'PUT' && c.path === '/api/v2/me/portfolio/7');
	assert.strictEqual(put.headers['X-Oryx-Expected-Revision'], '3');
	await settle();
	await t.window.fetch(`/api/user/${LEGACY_USER}/portfolio/7`, { method: 'DELETE' });
	const del = t.calls.find(c => c.method === 'DELETE' && c.path === '/api/v2/me/portfolio/7');
	assert.strictEqual(del.headers['X-Oryx-Expected-Revision'], '4');  // révision relue après le PUT
	assert.notStrictEqual(del.headers['X-Oryx-Operation-Id'], put.headers['X-Oryx-Operation-Id']);
	await settle();
	assertOnlyF2(t.calls);
	assert.strictEqual(t.window.localStorage.getItem('oryx_v2_portfolio'), null);
});

test('niveau : valeur locale ignorée avant connexion, puis PUT /me/level avec expected_revision', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	assert.ok(!t.calls.some(c => c.path === '/api/v2/me/level'));
	t.document.getElementById('level-btn-avance').click();
	await waitFor(() => t.calls.some(c => c.path === '/api/v2/me/level'));
	const put = t.calls.find(c => c.path === '/api/v2/me/level');
	assert.strictEqual(put.method, 'PUT');
	assert.deepStrictEqual(put.body, { level: 'avance', expected_revision: '0' });
	assertOnlyF2(t.calls);
});

test('thèses : vue reconstruite depuis analysis-overview et /me/theses/{id}', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	const res = await t.window.fetch(`/api/user/${LEGACY_USER}/theses`);
	const data = await res.json();
	assert.deepStrictEqual(data, [{ ticker: 'ORXA.PA', current_step: 'swot_final', updated_at: '2026-12-01T10:00:00Z',
		theses: [{ text: 'Thèse fictive Orexia.', created_at: '2026-12-01T10:00:00Z' }] }]);
	assertOnlyF2(t.calls);
});

test('fonctions sans route F2 : refus local, AUCUNE requête réseau, aucun repli', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const before = t.calls.length;
	const refusedBefore = t.demo().refused.length;
	const attempts = [
		['POST', '/web-chat'], ['POST', '/checklist'], ['GET', '/web-v2/fx-rate?from=USD&to=EUR'],
		['POST', '/web-v2/portfolio-analyze'], ['DELETE', `/api/user/${LEGACY_USER}/theses/ORXA.PA`],
		['GET', `/api/user/${LEGACY_USER}?x=1`], ['GET', 'https://example.invalid/data'], ['GET', '/health'],
	];
	for (const [method, url] of attempts) {
		const res = await t.window.fetch(url, { method, body: method === 'GET' ? undefined : '{}' });
		const body = await res.json();
		assert.strictEqual(body.success, false);
	}
	assert.strictEqual(t.calls.length, before);
	assert.strictEqual(t.demo().refused.length - refusedBefore, attempts.length);
});

test('recherche : catalogue fictif local (aucune requête, aucun cours), sélection vers Décrypter', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const before = t.calls.length;
	const hit = await (await t.window.fetch('/web-v2/search?q=orexia')).json();
	assert.deepStrictEqual([hit.success, hit.ticker, hit.name, hit.price], [true, 'ORXA.PA', 'Orexia Systemes SA', null]);
	assert.strictEqual((await (await t.window.fetch('/web-v2/search?q=LVMH')).json()).success, false);
	assert.strictEqual((await (await t.window.fetch('/web-v2/search?q=or')).json()).success, false);  // 3 caractères minimum
	t.document.getElementById('search-input').value = 'kambrel';
	t.document.getElementById('search-input').dispatchEvent(new t.window.KeyboardEvent('keydown', { key: 'Enter' }));
	const select = await waitFor(() => t.document.querySelector('#search-result .oryx-demo-f2-select'));
	assert.ok(select);
	select.click();
	assert.strictEqual(t.document.getElementById('ticker-decrypter').value, 'KAMB.AS');
	assert.ok(t.document.querySelector('.view[data-view="decrypter"]').classList.contains('visible'));
	assert.strictEqual(t.calls.length, before);
});

test('session révoquée (401) : panneau de connexion, génération oubliée', async () => {
	const t = mount({ script: { 'GET /api/v2/me/analysis-overview': () => jsonResponse(401, { error: 'session_invalid' }) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await t.window.fetch(`/api/user/${LEGACY_USER}/theses`);
	const panel = t.document.getElementById('oryx-demo-f2-auth');
	assert.strictEqual(panel.dataset.mode, 'login');
	assert.strictEqual(t.window.localStorage.getItem('oryx_demo_f2_generation_id'), null);
});

test('déconnexion : POST /logout avec la génération, aucun état oryx_ conservé', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	t.document.getElementById('oryx-demo-f2-logout').click();
	await waitFor(() => t.calls.some(c => c.path === '/api/auth/f2/logout'));
	await settle();
	const logout = t.calls.find(c => c.path === '/api/auth/f2/logout');
	assert.deepStrictEqual(logout.body, { generation_id: GENERATION });
	assert.strictEqual(logout.headers['X-Oryx-CSRF'], CSRF);
	const keys = [...Object.keys(t.window.localStorage), ...Object.keys(t.window.sessionStorage)];
	assert.deepStrictEqual(keys.filter(k => k.startsWith('oryx_')), []);
});
