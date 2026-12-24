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
		level: 'debutant', levelRevision: '0', userId: 'srv-user',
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
		if (state.revoked && p.startsWith('/api/v2/')) return jsonResponse(401, { error: 'session_invalid' });
		if (state.failPortfolio && p.startsWith('/api/v2/me/portfolio')) return jsonResponse(503, { error: 'temporarily_unavailable' });
		if (state.failList && p === '/api/v2/me/portfolio' && call.method === 'GET') return jsonResponse(503, { error: 'temporarily_unavailable' });
		if (p === '/api/auth/f2/csrf/bootstrap') return jsonResponse(200, { csrf_token: CSRF });
		if (p === '/api/auth/f2/session/resolve') return jsonResponse(200, { status: 'active', generation_id: call.body.generation_id });
		if (p === '/api/auth/f2/logout') return jsonResponse(200, { status: 'logged_out' });
		if (p === '/api/v2/me') return jsonResponse(200, { level: state.level, level_revision: state.levelRevision, user_id: state.userId });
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
		if (p === '/api/v2/me/education/turns') return jsonResponse(200, { response: 'Réponse Éducation à : ' + call.body.question,
			assistant_turn_id: call.body.client_turn_id, delivery_status: 'pending' });
		if (p === '/api/v2/me/coach/turns') return jsonResponse(200, { response: 'Réponse Coach à : ' + call.body.question,
			assistant_turn_id: call.body.client_turn_id, delivery_status: 'pending' });
		if (p === '/api/v2/me/portfolio-analysis/turns') return jsonResponse(200, { assistant_turn_id: call.body.client_turn_id,
			delivery_status: 'pending', response: call.body.context && call.body.question !== 'Autre question ?' ? 'Réponse Portefeuille à : ' + call.body.question
				: 'SITUATION\n\nFaits lus par F2.\n-----\nÀ RETENIR\n\nUne <question> ?' });
		if (p === '/api/v2/me/portfolio-analysis/ack') return jsonResponse(200, { assistant_turn_id: call.body.assistant_turn_id, delivery_status: 'delivered' });
		if (p === '/api/v2/me/coach/ack') return jsonResponse(200, { assistant_turn_id: call.body.assistant_turn_id, delivery_status: 'delivered' });
		if (p === '/api/v2/me/education/ack') return jsonResponse(200, { assistant_turn_id: call.body.assistant_turn_id, delivery_status: 'delivered' });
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

// local / session : contenu initial des stockages (simulation d'un
// rechargement : on remonte la page avec les stockages de la précédente).
// reloads() : rechargements demandés par la page (jsdom ne navigue pas et
// signale « Not implemented: navigation »).
function mount({ generation = GENERATION, script = {}, hash = '', local = null, session = null, setup = null } = {}) {
	const backend = fakeF2(script);
	if (setup) setup(backend.state);
	const virtualConsole = new VirtualConsole();
	let reloads = 0;
	virtualConsole.on('jsdomError', (e) => { if (/navigation/.test(e.message)) reloads++; });
	const dom = new JSDOM(PAGE, {
		url: 'http://localhost/demo-f2/' + hash,
		runScripts: 'dangerously',
		pretendToBeVisual: true,
		virtualConsole,
		beforeParse(window) {
			window.Response = Response;
			window.fetch = (input, init) => backend.handle(String(input), init);
			if (local || session) {
				for (const [k, v] of Object.entries(local || {})) window.localStorage.setItem(k, v);
				for (const [k, v] of Object.entries(session || {})) window.sessionStorage.setItem(k, v);
				return;
			}
			window.localStorage.setItem('oryx_user_id', LEGACY_USER);
			window.localStorage.setItem('oryx_v2_portfolio', JSON.stringify([{ id: 99, ticker: 'OLD', quantite: 1, prixAchat: 600 }]));
			if (generation) window.localStorage.setItem('oryx_demo_f2_generation_id', generation);
		},
	});
	const { window } = dom;
	return { dom, window, document: window.document, backend, calls: backend.calls, demo: () => window.__oryxDemoF2,
		reloads: () => reloads,
		storage: () => ({ local: { ...window.localStorage }, session: { ...window.sessionStorage } }),
		cards: () => [...window.document.querySelectorAll('.position-card .position-card-ticker')].map(n => n.textContent.split(' ')[0]) };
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
		['DELETE', `/api/user/${LEGACY_USER}/theses/ORXA.PA`],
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

test('Éducation : question et contexte seulement, historique de la vue, nouvelle conversation vide', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const turns = () => t.calls.filter(c => c.path === '/api/v2/me/education/turns');
	const send = async (text) => {
		const n = turns().length;
		t.document.getElementById('input-education').value = text;
		t.document.getElementById('send-education').click();
		await waitFor(() => turns().length === n + 1 && !t.document.getElementById('send-education').disabled);
	};
	await send('Première ?');
	await send('Seconde ?');
	const said = c => ({ question: c.body.question, context: c.body.context });
	assert.deepStrictEqual(turns().map(said), [
		{ question: 'Première ?', context: '' },
		{ question: 'Seconde ?', context: '[ASSISTANT] Réponse Éducation à : Première ?\n[USER] Première ?' }]);
	assert.strictEqual(turns()[0].method, 'POST');
	const shown = [...t.document.querySelectorAll('#msgs-education .msg.assistant')].map(n => n.textContent);
	assert.ok(shown.length === 2 && shown[1].includes('Réponse Éducation à : Seconde ?'));
	t.document.getElementById('new-convo-education').click();
	await send('Troisième ?');
	assert.deepStrictEqual(said(turns()[2]), { question: 'Troisième ?', context: '' });
	// J3-D3 : corps fermé, un identifiant par tour, une conversation par vue ouverte.
	for (const c of turns()) assert.deepStrictEqual(Object.keys(c.body).sort(), ['client_turn_id', 'context', 'conversation_key', 'question']);
	assert.strictEqual(new Set(turns().map(c => c.body.client_turn_id)).size, 3);
	assert.strictEqual(turns()[0].body.conversation_key, turns()[1].body.conversation_key);
	assert.notStrictEqual(turns()[1].body.conversation_key, turns()[2].body.conversation_key);
	// Le texte des échanges n'est jamais écrit dans le navigateur.
	assert.ok(!JSON.stringify(t.storage()).includes('Première'));
	assertOnlyF2(t.calls);
});

test('Éducation : ACK après l\u2019affichage, avant tout tour suivant ; jamais sans affichage', async () => {
	let refuseAck = true;
	const t = mount({ script: { 'POST /api/v2/me/education/ack': () => (refuseAck ? jsonResponse(503, { error: 'temporarily_unavailable' }) : undefined) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const education = () => t.calls.filter(c => c.path.startsWith('/api/v2/me/education/'));
	const send = async (text) => {
		t.document.getElementById('input-education').value = text;
		t.document.getElementById('send-education').click();
		await waitFor(() => education().some(c => c.body.question === text) && !t.document.getElementById('send-education').disabled);
	};
	await send('Première ?');
	await waitFor(() => education().length === 2);  // ACK refusé une première fois
	refuseAck = false;
	await send('Seconde ?');
	await waitFor(() => education().length === 5);
	const [first, , retried, second, last] = education();
	assert.deepStrictEqual(education().map(c => c.path.split('/').pop()), ['turns', 'ack', 'ack', 'turns', 'ack']);
	assert.deepStrictEqual(retried.body, { conversation_key: first.body.conversation_key, assistant_turn_id: first.body.client_turn_id });
	assert.strictEqual(last.body.assistant_turn_id, second.body.client_turn_id);
	// Réponse reçue mais jamais insérée dans la vue : aucun ACK.
	const session_id = t.window.localStorage.getItem('oryx_v2_session_education');
	await t.window.fetch('/web-chat', { method: 'POST', body: JSON.stringify({ session_id, message: 'Hors vue ?' }) });
	await new Promise(resolve => setTimeout(resolve, 2500));
	assert.strictEqual(education().filter(c => c.path.endsWith('/ack')).length, 3);
	assertOnlyF2(t.calls);
});

// Messages assistant insérés dans la vue Éducation sans être la réponse d'un tour.
const insertElsewhere = (t, text) => t.window.eval(`addMessage('msgs-education', ${JSON.stringify(text)}, 'assistant', 'education')`);
const educationAcks = t => t.calls.filter(c => c.path === '/api/v2/me/education/ack').map(c => c.body);
async function mountedEducation(options) {
	const t = mount(options);
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const session_id = () => t.window.localStorage.getItem('oryx_v2_session_education');
	const fetchOnly = async message => (await t.window.fetch('/web-chat', { method: 'POST', body: JSON.stringify({ session_id: session_id(), message }) })).json();
	const turnOf = question => t.calls.find(c => c.path === '/api/v2/me/education/turns' && c.body.question === question);
	const send = text => {
		t.document.getElementById('input-education').value = text;
		t.document.getElementById('send-education').click();
	};
	return { t, fetchOnly, turnOf, send };
}

test('Éducation : un autre message assistant n\u2019est jamais un affichage de la réponse', async () => {
	const { t, fetchOnly } = await mountedEducation();
	await fetchOnly('Jamais insérée ?');
	insertElsewhere(t, 'Un tout autre message.');
	await new Promise(resolve => setTimeout(resolve, 2300));
	assert.deepStrictEqual(educationAcks(t), []);
});

test('Éducation : deux réponses attendues, une seule insérée -> un seul ACK, le bon', async () => {
	const { t, fetchOnly, turnOf } = await mountedEducation();
	const [, second] = await Promise.all([fetchOnly('Perdue ?'), fetchOnly('Affichée ?')]);
	insertElsewhere(t, second.response);
	await new Promise(resolve => setTimeout(resolve, 2300));
	assert.deepStrictEqual(educationAcks(t).map(b => b.assistant_turn_id), [turnOf('Affichée ?').body.client_turn_id]);
});

test('Éducation : vue vidée pendant la génération -> la réponse réellement insérée est confirmée', async () => {
	let release;
	const gate = new Promise(resolve => { release = resolve; });
	let held = true;
	const { t, turnOf, send } = await mountedEducation({ script: { 'POST /api/v2/me/education/turns': async call => {
		if (!held) await gate;
		return jsonResponse(200, { response: 'Réponse à : ' + call.body.question, assistant_turn_id: call.body.client_turn_id, delivery_status: 'pending' });
	} } });
	send('Première ?');
	await waitFor(() => educationAcks(t).length === 1);
	held = false;
	send('Seconde ?');
	await waitFor(() => turnOf('Seconde ?'));
	t.document.getElementById('new-convo-education').click();  // le nombre de messages retombe à zéro
	release();
	await waitFor(() => educationAcks(t).length === 2);
	const [, last] = educationAcks(t);
	assert.deepStrictEqual(last, { conversation_key: turnOf('Seconde ?').body.conversation_key, assistant_turn_id: turnOf('Seconde ?').body.client_turn_id });
});

test('Éducation : réponses identiques en attente ensemble -> affichage ambigu, aucun ACK', async () => {
	const { t, fetchOnly } = await mountedEducation({ script: { 'POST /api/v2/me/education/turns': call => jsonResponse(200,
		{ response: 'Même texte.', assistant_turn_id: call.body.client_turn_id, delivery_status: 'pending' }) } });
	const [first] = await Promise.all([fetchOnly('Un ?'), fetchOnly('Deux ?')]);
	insertElsewhere(t, first.response);
	await new Promise(resolve => setTimeout(resolve, 2300));
	assert.deepStrictEqual(educationAcks(t), []);
});

test('Éducation : deux affichages dont les ACK échouent -> les deux sont confirmés ensuite', async () => {
	let refuse = true;
	const { t, turnOf, send } = await mountedEducation({ script: { 'POST /api/v2/me/education/ack': () => (refuse ? jsonResponse(503, { error: 'temporarily_unavailable' }) : undefined) } });
	send('Première ?');
	await waitFor(() => educationAcks(t).length >= 1);
	send('Seconde ?');
	await waitFor(() => educationAcks(t).some(b => turnOf('Seconde ?') && b.assistant_turn_id === turnOf('Seconde ?').body.client_turn_id));
	refuse = false;
	const before = educationAcks(t).length;
	send('Troisième ?');
	await waitFor(() => turnOf('Troisième ?'));
	const retried = educationAcks(t).slice(before).map(b => b.assistant_turn_id);
	for (const q of ['Première ?', 'Seconde ?']) assert.ok(retried.includes(turnOf(q).body.client_turn_id), q);
});

test('Éducation : contexte borné ; échec F2 -> message, aucun repli, rien dans l\u2019historique', async () => {
	let fail = true;
	const t = mount({ script: { 'POST /api/v2/me/education/turns': () => (fail ? jsonResponse(503, { error: 'provider_unavailable' }) : undefined) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const session_id = t.window.localStorage.getItem('oryx_v2_session_education');
	const ask = async (message) => (await t.window.fetch('/web-chat', { method: 'POST', body: JSON.stringify({ session_id, message, level: 'avance' }) })).json();
	const refused = await ask('Perdue ?');
	assert.strictEqual(refused.success, false);
	assert.ok(/réessaie/.test(refused.error));
	fail = false;
	for (let i = 0; i < 9; i++) assert.strictEqual((await ask(i + 'é'.repeat(3000))).success, true);
	const last = t.calls.filter(c => c.path === '/api/v2/me/education/turns').pop().body;
	assert.ok(Buffer.byteLength(last.context) <= 32768 && last.context.startsWith('[ASSISTANT] Réponse Éducation à : 7'));
	assert.ok(!last.context.includes('Perdue'));
});

test('Coach : ses propres routes, sa propre conversation ; ACK de la vue Coach seulement', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const sent = view => t.calls.filter(c => c.path.startsWith(`/api/v2/me/${view}/`));
	const send = async (view, text) => {
		const n = sent(view).length;
		t.document.getElementById('input-' + view).value = text;
		t.document.getElementById('send-' + view).click();
		await waitFor(() => sent(view).length === n + 2 && !t.document.getElementById('send-' + view).disabled);
	};
	await send('coach', 'Je garde ?');
	await send('education', 'Un coût fixe ?');
	await send('coach', 'Et ensuite ?');
	assert.deepStrictEqual(sent('coach').map(c => c.path.split('/').pop()), ['turns', 'ack', 'turns', 'ack']);
	assert.deepStrictEqual(sent('education').map(c => c.path.split('/').pop()), ['turns', 'ack']);
	const [first, firstAck, second] = sent('coach');
	assert.deepStrictEqual(Object.keys(first.body).sort(), ['client_turn_id', 'context', 'conversation_key', 'question']);
	assert.strictEqual(firstAck.body.assistant_turn_id, first.body.client_turn_id);
	assert.strictEqual(second.body.context, '[ASSISTANT] Réponse Coach à : Je garde ?\n[USER] Je garde ?');  // rien d'Éducation
	assert.notStrictEqual(first.body.conversation_key, sent('education')[0].body.conversation_key);
	assertOnlyF2(t.calls);
});

test('Coach : même texte inséré dans la vue Éducation -> jamais un affichage de Coach', async () => {
	const { t } = await mountedEducation();
	const session_id = t.window.localStorage.getItem('oryx_v2_session_coach');
	const reply = await (await t.window.fetch('/web-chat', { method: 'POST', body: JSON.stringify({ session_id, message: 'Perdue ?' }) })).json();
	insertElsewhere(t, reply.response);
	t.window.eval(`addMessage('msgs-education', ${JSON.stringify(reply.response)}, 'assistant', 'coach')`);
	await new Promise(resolve => setTimeout(resolve, 2300));
	assert.ok(!t.calls.some(c => c.path.endsWith('/coach/ack') || c.path.endsWith('/education/ack')));
});

test('Portefeuille : rapport F2 sans le résumé du navigateur, ACK après affichage, réponse facultative', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const sent = () => t.calls.filter(c => c.path.startsWith('/api/v2/me/portfolio-analysis/'));
	const kinds = () => sent().map(c => c.path.split('/').pop()).join();
	// Aucun cours dans la vue : le total n'est jamais présenté comme nul.
	assert.match(await waitFor(() => /indisponible/.test(t.document.querySelector('.portfolio-summary-value').textContent)
		&& t.document.querySelector('.portfolio-summary-value').textContent), /^indisponible/);
	t.document.getElementById('pf-analyze-btn').click();
	await waitFor(() => kinds() === 'turns,ack');
	const [report, ack] = sent();
	assert.deepStrictEqual(Object.keys(report.body).sort(), ['client_turn_id', 'context', 'conversation_key', 'question']);
	assert.strictEqual(report.body.context, '');
	assert.ok(!JSON.stringify(report.body).includes('ORXA'));  // résumé calculé par web-v2 : jamais transmis
	assert.deepStrictEqual(ack.body, { conversation_key: report.body.conversation_key, assistant_turn_id: report.body.client_turn_id });
	const reply = async (text, expected) => {
		t.document.querySelector('#oryx-demo-f2-exchange textarea').value = text;
		t.document.querySelector('#oryx-demo-f2-exchange button').click();
		await waitFor(() => kinds() === expected);
	};
	assert.strictEqual(t.document.querySelectorAll('#oryx-demo-f2-exchange').length, 1);
	await reply('   ', 'turns,ack');  // message vide : rien n'est envoyé
	await reply('Mon <b>idée</b>', 'turns,ack,turns,ack');
	assert.strictEqual(sent()[2].body.question, 'Mon <b>idée</b>');
	assert.strictEqual(sent()[2].body.conversation_key, report.body.conversation_key);
	assert.ok(sent()[2].body.context.endsWith('[USER] Analyse mon portefeuille comme un ensemble.'));
	assert.deepStrictEqual([...t.document.querySelectorAll('#oryx-demo-f2-exchange .msg')].map(n => n.textContent),
		['Mon <b>idée</b>', 'Réponse Portefeuille à : Mon <b>idée</b>']);  // texte échappé
	assert.ok(!t.document.querySelector('#oryx-demo-f2-exchange .msg b'));
	// Nouvelle question dans la même conversation : les faits qu'elle rappelle sont mis en forme, puis confirmés.
	await reply('Autre question ?', 'turns,ack,turns,ack,turns,ack');
	const [, , , fresh] = t.document.querySelectorAll('#oryx-demo-f2-exchange .msg');
	assert.deepStrictEqual([...fresh.querySelectorAll('h3')].map(n => n.textContent), ['SITUATION', 'À RETENIR']);
	assert.strictEqual(sent()[5].body.assistant_turn_id, sent()[4].body.client_turn_id);
	// Nouveau rapport : nouvelle conversation, sans historique.
	t.document.getElementById('pf-analyze-btn').click();
	await waitFor(() => kinds() === 'turns,ack,turns,ack,turns,ack,turns,ack');
	assert.notStrictEqual(sent()[6].body.conversation_key, report.body.conversation_key);
	assert.strictEqual(sent()[6].body.context, '');
	assert.ok(!JSON.stringify(t.storage()).includes('idée'));
	assertOnlyF2(t.calls);
});

test('Portefeuille : réponse F2 en échec -> message, aucun ACK, aucune zone de réponse', async () => {
	const t = mount({ script: { 'POST /api/v2/me/portfolio-analysis/turns': () => jsonResponse(503, { error: 'provider_unavailable' }) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	t.document.getElementById('pf-analyze-btn').click();
	await waitFor(() => /réessaie/.test(t.document.getElementById('pf-analysis-zone').textContent));
	assert.ok(!t.document.querySelector('.portfolio-analysis') && !t.document.getElementById('oryx-demo-f2-exchange'));
	assert.ok(!t.calls.some(c => c.path.endsWith('/portfolio-analysis/ack')));
	assertOnlyF2(t.calls);
});

test('/web-chat : une session d\u2019aucune vue connue reste refusée localement', async () => {
	const t = mount();
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	const before = t.calls.length;
	const body = JSON.stringify({ session_id: 'inconnue', message: 'Bonjour' });
	assert.strictEqual((await (await t.window.fetch('/web-chat', { method: 'POST', body })).json()).success, false);
	assert.strictEqual(t.calls.length, before);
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

test('session révoquée (401) : génération oubliée, état purgé, page rechargée', async () => {
	const t = mount({ script: { 'GET /api/v2/me/analysis-overview': () => jsonResponse(401, { error: 'session_invalid' }) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await t.window.fetch(`/api/user/${LEGACY_USER}/theses`);
	await waitFor(() => t.reloads() > 0);
	assert.strictEqual(t.reloads(), 1);
	assert.strictEqual(t.window.localStorage.getItem('oryx_demo_f2_generation_id'), null);
});

test('session stockée que F2 ne reconnaît plus au démarrage : purge et rechargement', async () => {
	const t = mount({ script: { 'POST /api/auth/f2/session/resolve': () => jsonResponse(401, { error: 'session_invalid' }) } });
	await waitFor(() => t.reloads() > 0);
	assert.deepStrictEqual(t.storage().session, { oryx_demo_f2_notice: 'session_lost' });
	assert.deepStrictEqual(Object.keys(t.storage().local).filter(k => k.startsWith('oryx_')), []);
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
	await waitFor(() => t.reloads() > 0);
	const keys = [...Object.keys(t.window.localStorage), ...Object.keys(t.window.sessionStorage)];
	assert.deepStrictEqual(keys.filter(k => k.startsWith('oryx_')), ['oryx_demo_f2_notice']);  // code non secret du message
});


// ---------------------------------------------------------------------------
// Audit J2-B : déconnexion confirmée par F2, aucune donnée d'un utilisateur
// précédent après perte de session, portefeuille = état confirmé par F2.
// ---------------------------------------------------------------------------
const notice = (t) => t.document.querySelector('#oryx-demo-f2-notice');
const authMessage = (t) => (t.document.querySelector('#oryx-demo-f2-auth .oryx-demo-f2-message') || {}).textContent || '';

async function readyWithPortfolio(options = {}) {
	const t = mount(options);
	await waitFor(() => t.demo() && t.demo().isReady());
	await waitFor(() => t.cards().length > 0);
	await settle();
	return t;
}

for (const [label, failure] of [
	['503', () => jsonResponse(503, { error: 'temporarily_unavailable' })],
	['403 origine', () => jsonResponse(403, { error: 'origin_refused' })],
	['échec réseau', () => Promise.reject(new TypeError('network'))],
]) {
	test(`déconnexion non confirmée par F2 (${label}) : session conservée, aucun succès affiché`, async () => {
		const t = await readyWithPortfolio({ script: { 'POST /api/auth/f2/logout': failure } });
		const before = t.storage();
		t.document.getElementById('oryx-demo-f2-logout').click();
		await waitFor(() => t.calls.some(c => c.path === '/api/auth/f2/logout'));
		await settle(120);
		assert.strictEqual(t.reloads(), 0);
		assert.deepStrictEqual(t.storage(), before);  // rien n'est effacé : la session F2 reste active
		assert.ok(t.document.getElementById('oryx-demo-f2-bar').classList.contains('visible'));
		assert.ok(!t.document.getElementById('oryx-demo-f2-auth').classList.contains('visible'));
		assert.match(notice(t).textContent, /Déconnexion non confirmée/);
		assert.ok(!t.document.getElementById('oryx-demo-f2-logout').disabled);  // nouvel essai possible
	});
}

test('déconnexion confirmée (200 logged_out) : purge, rechargement, puis message de confirmation', async () => {
	const t = await readyWithPortfolio();
	t.document.getElementById('oryx-demo-f2-logout').click();
	await waitFor(() => t.reloads() > 0);
	const after = t.storage();
	assert.deepStrictEqual(Object.keys(after.local).filter(k => k.startsWith('oryx_')), []);
	assert.deepStrictEqual(after.session, { oryx_demo_f2_notice: 'logged_out' });
	const next = mount({ local: after.local, session: after.session });
	await settle(120);
	assert.strictEqual(next.document.getElementById('oryx-demo-f2-auth').dataset.mode, 'login');
	assert.match(authMessage(next), /Déconnexion confirmée par F2/);
	assert.strictEqual(next.window.sessionStorage.getItem('oryx_demo_f2_notice'), null);
	assert.strictEqual(next.calls.length, 0);
});

test('déconnexion refusée par F2 car session déjà invalide (401) : jamais présentée comme réussie', async () => {
	const t = await readyWithPortfolio({ script: { 'POST /api/auth/f2/logout': () => jsonResponse(401, { error: 'session_invalid' }) } });
	t.document.getElementById('oryx-demo-f2-logout').click();
	await waitFor(() => t.reloads() > 0);
	const after = t.storage();
	assert.deepStrictEqual(after.session, { oryx_demo_f2_notice: 'session_lost' });
	const next = mount({ local: after.local, session: after.session });
	await settle(120);
	assert.match(authMessage(next), /Session expirée ou révoquée/);
	assert.doesNotMatch(authMessage(next), /Déconnexion confirmée/);
});

test("perte de session (401) puis connexion d'une autre identité : aucune donnée du précédent utilisateur", async () => {
	// Utilisateur A : portefeuille, conversation Décrypter, réservation d'ACK en attente.
	const a = await readyWithPortfolio({ script: { 'POST /api/v2/me/decryptage/ack': () => jsonResponse(503, { error: 'temporarily_unavailable' }) } });
	a.document.getElementById('ticker-decrypter').value = 'ORXA.PA';
	a.document.getElementById('input-decrypter').value = 'Question privée de A';
	a.document.getElementById('send-decrypter').click();
	await waitFor(() => a.calls.some(c => c.path === '/api/v2/me/decryptage/ack'), 800);
	await settle();
	assert.ok(a.window.localStorage.getItem('oryx_demo_f2_reservations'));
	// La session de A est révoquée côté serveur.
	a.backend.state.revoked = true;
	await a.window.fetch(`/api/user/${LEGACY_USER}/theses`).catch(() => null);
	await waitFor(() => a.reloads() > 0);
	const after = a.storage();
	assert.deepStrictEqual(Object.keys(after.local).filter(k => k.startsWith('oryx_')), []);
	assert.deepStrictEqual(after.session, { oryx_demo_f2_notice: 'session_lost' });

	// Page rechargée : connexion de B dans le même navigateur.
	const b = mount({ local: after.local, session: after.session, setup: (st) => {
		st.userId = 'srv-user-b';
		st.positions = [{ position_id: '21', position_revision: '0', ticker: 'KAMB.AS', quantity: '3', purchase_price: '40', target_percent: null,
			envelope: 'CTO', data_status: 'valid', numeric_encoding: 'binary64-decimal-v1', validation_issues: [] }];
	}, script: {
		'POST /api/auth/f2/sign-in/start': () => jsonResponse(202, { status: 'code_sent', operation_id: 'op-b', candidate_id: 'cand-b' }),
		'POST /api/auth/f2/sign-in/verify': () => jsonResponse(200, { status: 'authenticated', generation_id: 'gen-b' }),
	} });
	await settle(120);
	assert.match(authMessage(b), /Session expirée ou révoquée/);
	b.document.querySelector('#oryx-demo-f2-sign-in input[name=email]').value = 'b@demo.invalid';
	b.document.querySelector('#oryx-demo-f2-sign-in button').click();
	await waitFor(() => b.document.getElementById('oryx-demo-f2-auth').dataset.mode === 'sign-in-code');
	b.document.querySelector('#oryx-demo-f2-sign-in-code input[name=code]').value = '12345678';
	b.document.querySelector('#oryx-demo-f2-sign-in-code button').click();
	await waitFor(() => b.demo().isReady());
	await waitFor(() => b.cards().length > 0);
	await settle();
	assert.deepStrictEqual(b.cards(), ['KAMB.AS']);
	assert.strictEqual(b.document.querySelectorAll('#msgs-decrypter .msg.user, #msgs-decrypter .msg.assistant').length, 0);
	const stored = JSON.stringify(b.storage());
	assert.ok(!stored.includes('resv-0001') && !stored.includes('Question privée de A') && !stored.includes(GENERATION));
	assert.ok(b.calls.filter(c => c.path.startsWith('/api/v2/')).every(c => c.headers['X-Oryx-Generation-Id'] === 'gen-b'));
	assert.ok(!b.calls.some(c => c.path === '/api/v2/me/decryptage/ack'));  // aucune réservation de A rejouée
});

test("changement d'identité détecté sur /me (user_id différent) : traité comme une perte de session", async () => {
	const t = await readyWithPortfolio();
	t.backend.state.userId = 'srv-user-other';
	await t.window.fetch(`/api/user/${LEGACY_USER}`);
	await waitFor(() => t.reloads() > 0);
	assert.deepStrictEqual(t.storage().session, { oryx_demo_f2_notice: 'session_lost' });
	assert.deepStrictEqual(Object.keys(t.storage().local).filter(k => k.startsWith('oryx_')), []);
});

test("autre onglet : changement de génération -> rechargement immédiat de celui-ci", async () => {
	const t = await readyWithPortfolio();
	const event = new t.window.StorageEvent('storage', { key: 'oryx_demo_f2_generation_id', oldValue: GENERATION, newValue: null });
	t.window.dispatchEvent(event);
	await waitFor(() => t.reloads() > 0);
	assert.strictEqual(t.reloads(), 1);
});

test('démarrage sans session : tout reste d\u2019un utilisateur précédent est purgé avant le script web-v2', async () => {
	const t = mount({ local: { oryx_v2_session_coach: 'old', oryx_pending_delivery_acks_v1: '[{"x":1}]', oryx_demo_f2_reservations: '{"a":"b"}',
		oryx_level: 'avance', oryx_user_id: 'old-user', other_app_key: 'kept' }, session: { oryx_v2_session_decrypter: 'old-conv' } });
	await settle(120);
	const { local, session } = t.storage();
	assert.strictEqual(local.other_app_key, 'kept');
	for (const k of ['oryx_pending_delivery_acks_v1', 'oryx_demo_f2_reservations']) assert.ok(!(k in local), k);
	assert.notStrictEqual(local.oryx_level, 'avance');
	assert.notStrictEqual(local.oryx_user_id, 'old-user');
	assert.notStrictEqual(session.oryx_v2_session_decrypter, 'old-conv');
	assert.notStrictEqual(local.oryx_v2_session_coach, 'old');
});

// Portefeuille : seules les positions confirmées par F2 sont affichées.
const F2_DOWN = () => jsonResponse(503, { error: 'temporarily_unavailable' });

test('ajout refusé par F2 : aucune position créée localement, message explicite', async () => {
	const t = await readyWithPortfolio();
	t.backend.state.failPortfolio = true;  // POST et relecture indisponibles
	t.document.getElementById('pf-ticker').value = 'VELU.PA';
	t.document.getElementById('pf-quantite').value = '5';
	t.document.getElementById('pf-add-btn').click();
	await waitFor(() => t.calls.filter(c => c.method === 'POST' && c.path === '/api/v2/me/portfolio').length > 0);
	await settle(120);
	assert.deepStrictEqual(t.cards(), ['ORXA.PA']);
	assert.match(notice(t).textContent, /non enregistrée/);
	assert.strictEqual(t.window.localStorage.getItem('oryx_v2_portfolio'), null);
});

test('ajout en échec réseau (renvoi compris) : aucune position fictive affichée', async () => {
	const t = await readyWithPortfolio({ script: { 'POST /api/v2/me/portfolio': () => Promise.reject(new TypeError('network')) } });
	t.backend.state.failList = true;
	t.document.getElementById('pf-ticker').value = 'VELU.PA';
	t.document.getElementById('pf-quantite').value = '5';
	t.document.getElementById('pf-add-btn').click();
	await waitFor(() => t.calls.filter(c => c.method === 'POST' && c.path === '/api/v2/me/portfolio').length === 2);
	await settle(120);
	assert.deepStrictEqual(t.cards(), ['ORXA.PA']);
	assert.match(notice(t).textContent, /non enregistrée/);
});

test('modification refusée par F2 : valeurs confirmées conservées à l\u2019écran', async () => {
	const t = await readyWithPortfolio();
	t.backend.state.failPortfolio = true;
	t.document.querySelector('.position-card-edit[data-id="7"]').click();
	await waitFor(() => t.document.getElementById('pf-edit-quantite-7'));
	t.document.getElementById('pf-edit-quantite-7').value = '999';
	t.document.querySelector('.position-edit-save[data-id="7"]').click();
	await waitFor(() => t.calls.some(c => c.method === 'PUT' && c.path === '/api/v2/me/portfolio/7'));
	await settle(120);
	t.document.querySelector('.position-card-edit[data-id="7"]').click();
	await waitFor(() => t.document.getElementById('pf-edit-quantite-7'));
	assert.strictEqual(t.document.getElementById('pf-edit-quantite-7').value, '10');
	assert.match(notice(t).textContent, /non enregistrée/);
});

test('suppression refusée par F2 : la position reste affichée', async () => {
	const t = await readyWithPortfolio();
	t.backend.state.failPortfolio = true;
	t.document.querySelector('.position-card-delete[data-id="7"]').click();
	await waitFor(() => t.calls.some(c => c.method === 'DELETE' && c.path === '/api/v2/me/portfolio/7'));
	await settle(120);
	assert.deepStrictEqual(t.cards(), ['ORXA.PA']);
	assert.match(notice(t).textContent, /non enregistrée/);
});

test('ajout confirmé par F2 : position affichée une seule fois, telle que F2 l\u2019a enregistrée', async () => {
	const t = await readyWithPortfolio();
	t.backend.state.failList = true;  // la position vient de la réponse 201 elle-même
	t.document.getElementById('pf-ticker').value = 'velu.pa';
	t.document.getElementById('pf-quantite').value = '5';
	t.document.getElementById('pf-add-btn').click();
	await waitFor(() => t.cards().length === 2);
	await settle(120);
	assert.deepStrictEqual(t.cards(), ['ORXA.PA', 'VELU.PA']);
	assert.ok(!notice(t) || notice(t).textContent === '');
});

// --------------------------------------------------------------------------
// J3-G — progression dans la vue Profil
// --------------------------------------------------------------------------

const PROGRESSION = 'GET /api/v2/me/progression';
const UNOBSERVED = { status: 'not_observed', stage_label: 'Pas encore observé par Oryx', coverage: 'none', capabilities: [] };
function twelve(overrides = {}) {
	return { competencies: Array.from({ length: 12 }, (_, i) => ({ label: `Compétence ${i + 1}`, ...UNOBSERVED, ...overrides[i] })) };
}
async function openProfile(t) {
	t.document.querySelector('.nav-item[data-nav="accueil"]').click();
	await settle();
	t.document.querySelector('.tool-item[data-tool="profil"]').click();
	await settle();
}
const zone = t => t.document.querySelector('#oryx-demo-f2-progression');
const skills = t => [...t.document.querySelectorAll('.oryx-demo-f2-skill')];

test('Profil : douze cartes F2 dans l\u2019ordre reçu, statuts distincts, aucun score, texte échappé', async () => {
	const t = mount({ script: { [PROGRESSION]: () => jsonResponse(200, twelve({
		3: { status: 'stage', stage_label: 'Utilisé en situation', coverage: 'localized', capabilities: ['Revenus <b>x</b>', 'Coûts'] },
		6: { status: 'without_stage', stage_label: 'Encore peu observé par Oryx' },
		8: { status: 'stage', stage_label: 'Mécanisme compris', coverage: 'competency_only' },
	})) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await settle();
	assert.ok(!t.calls.some(c => c.path.includes('progression')));  // lue à l'ouverture seulement
	await openProfile(t);
	assert.deepStrictEqual(skills(t).map(c => c.querySelector('h4').textContent),
		Array.from({ length: 12 }, (_, i) => `Compétence ${i + 1}`));
	assert.deepStrictEqual([0, 3, 6, 8].map(i => skills(t)[i].dataset.status), ['not_observed', 'stage', 'without_stage', 'stage']);
	assert.deepStrictEqual([...skills(t)[3].querySelectorAll('li')].map(n => n.textContent), ['Revenus <b>x</b>', 'Coûts']);
	assert.ok(!zone(t).querySelector('b'));
	assert.strictEqual(skills(t)[0].textContent, 'Compétence 1Pas encore observé par Oryx');
	assert.match(skills(t)[6].textContent, /Encore peu observé par Oryx.*sans pouvoir établir un acquis/);
	assert.ok(!skills(t)[8].querySelector('li'));
	assert.doesNotMatch(zone(t).textContent.replace(/Compétence \d+/g, ''), /\d|%|score|niveau \w+ sur/i);
	// Niveau déclaré au-dessus, progression observée en dessous : deux sections nommées.
	assert.deepStrictEqual([...t.document.querySelectorAll('.view[data-view="profil"] h3')].map(n => n.textContent),
		['Le niveau que tu déclares', "Ce qu'Oryx a observé"]);
	assertOnlyF2(t.calls);
});

test('Profil : relue à chaque ouverture, jamais écrite ni conservée ; le niveau déclaré n\u2019y change rien', async () => {
	let version = 0;
	const t = mount({ script: { [PROGRESSION]: () => jsonResponse(200, twelve({ 0: { stage_label: `Lecture ${++version}` } })) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await openProfile(t);
	assert.match(skills(t)[0].textContent, /Lecture 1/);
	const shown = zone(t).innerHTML;
	t.document.getElementById('level-btn-avance').click();
	await waitFor(() => t.calls.some(c => c.path === '/api/v2/me/level'));
	await settle();
	assert.strictEqual(zone(t).innerHTML, shown);
	await openProfile(t);
	assert.match(skills(t)[0].textContent, /Lecture 2/);
	const reads = t.calls.filter(c => c.path.includes('progression'));
	assert.deepStrictEqual(reads.map(c => [c.method, c.body]), [['GET', null], ['GET', null]]);
	assert.ok(!JSON.stringify(t.storage()).includes('Lecture'));
});

test('Profil : refus, réseau coupé ou réponse inattendue -> message, jamais des cartes vides ni les anciennes', async () => {
	let answer = () => jsonResponse(200, twelve());
	const t = mount({ script: { [PROGRESSION]: () => answer() } });
	await waitFor(() => t.demo() && t.demo().isReady());
	for (const broken of [
		() => jsonResponse(503, { error: 'temporarily_unavailable' }),
		() => { throw new TypeError('réseau'); },
		() => jsonResponse(200, { competencies: [] }),
		() => jsonResponse(200, { competencies: twelve().competencies.slice(1) }),
		() => jsonResponse(200, {}),
	]) {
		answer = () => jsonResponse(200, twelve());
		await openProfile(t);
		assert.strictEqual(skills(t).length, 12);
		answer = broken;
		await openProfile(t);
		assert.strictEqual(skills(t).length, 0);
		assert.match(zone(t).textContent, /ne peut pas être affichée pour le moment\. Cela ne dit rien de tes compétences/);
	}
});

test('Profil : une réponse lente ne remplace jamais une lecture plus récente', async () => {
	const waiting = [];
	const t = mount({ script: { [PROGRESSION]: () => new Promise(done => waiting.push(done)) } });
	await waitFor(() => t.demo() && t.demo().isReady());
	await openProfile(t);
	await openProfile(t);
	assert.strictEqual(waiting.length, 2);
	waiting[1](jsonResponse(200, twelve({ 0: { stage_label: 'récente' } })));
	await settle();
	waiting[0](jsonResponse(200, twelve({ 0: { stage_label: 'ancienne' } })));
	await settle();
	assert.match(skills(t)[0].textContent, /récente/);
});
