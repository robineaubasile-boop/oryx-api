// Démonstration isolée F2 (J2-B) — raccordement de l'interface web-v2 au
// VÉRITABLE backend F2, dans le seul périmètre de la démonstration.
//
// Chargé par la page /demo-f2/ (tests/demo_f2/frontend.py) AVANT le script
// de web-v2/index.html, inchangé. web-v2 reste servi tel quel en production
// (route /web-v2 toujours 404 dans le registre F2) : rien ici ne s'applique
// hors de la démonstration.
//
// Principe : l'interface existante garde ses écrans et sa logique ; ses
// appels d'API historiques sont traduits, côté navigateur, vers les routes F2
// (/api/auth/f2/*, /api/v2/*). AUCUN appel n'atteint une route historique :
// - un appel historique raccordé est traduit en appels F2 ;
// - tout autre appel est refusé localement (aucune requête réseau) et
//   consigné dans __oryxDemoF2.refused ; il n'y a aucun repli.
//
// Contrats F2 respectés :
// - authentification : invitation (begin -> complete), liaison e-mail OTP,
//   connexion OTP (start -> verify), POST /session/resolve avant toute
//   route personnelle, déconnexion POST /logout ;
// - CSRF : jeton de GET /csrf/bootstrap (lié au cookie
//   __Host-oryx-csrf-binding), en-tête X-Oryx-CSRF sur chaque mutation ;
//   Origin et Sec-Fetch-Site sont posés par le navigateur (même origine) ;
// - génération de session : X-Oryx-Generation-Id sur /api/v2/* ; le cookie
//   de session (HttpOnly) n'est jamais lisible ici ;
// - Décrypter : 202 -> renvoi de la MÊME intention (même client_turn_id) ;
//   ACK par reservation_id + conversation_key + assistant_turn_id ;
// - portefeuille : X-Oryx-Operation-Id par opération logique (réutilisé en
//   cas de renvoi), X-Oryx-Expected-Revision pour PUT / DELETE ;
// - aucun user_id client n'est transmis (le principal est celui du serveur).
//
// Stockage navigateur (identifiants NON secrets uniquement) :
// - oryx_demo_f2_generation_id : génération de session (le justificatif
//   reste le cookie HttpOnly) ;
// - oryx_demo_f2_reservations : assistant_turn_id -> reservation_id des
//   réponses non encore acquittées (aucun texte, aucune donnée financière).
// Jamais stockés : jeton CSRF (mémoire), codes OTP, jeton d'invitation
// (lu dans le fragment #invitation=..., jamais envoyé au serveur en URL,
// effacé de la barre d'adresse aussitôt).
(function () {
	'use strict';

	const AUTH = '/api/auth/f2';
	const V2 = '/api/v2';
	const GENERATION_KEY = 'oryx_demo_f2_generation_id';
	const RESERVATIONS_KEY = 'oryx_demo_f2_reservations';
	const TURN_ACCEPTED_RETRIES = 40;
	const TURN_ACCEPTED_DELAY_MS = 250;
	// Entreprises FICTIVES de la démonstration (mêmes que
	// tests/demo_f2/simulators.py ; vérifié par tests/test_demo_f2.py).
	const DEMO_COMPANIES = [
		{ ticker: 'ORXA.PA', name: 'Orexia Systemes SA' },
		{ ticker: 'VELU.PA', name: 'Velunor Energies SA' },
		{ ticker: 'KAMB.AS', name: 'Kambrel Foods NV' },
	];
	const UNAVAILABLE = 'Non raccordé dans la démonstration F2 : aucune route F2 ne porte cette fonction.';

	const realFetch = window.fetch.bind(window);
	const refused = [];
	const trace = [];

	// -----------------------------------------------------------------------
	// État de session
	// -----------------------------------------------------------------------
	let csrfToken = null;
	let generationId = localStorage.getItem(GENERATION_KEY);
	let profile = null;  // dernière réponse GET /api/v2/me
	let isReady = false;
	let releaseReady;
	const ready = new Promise(resolve => { releaseReady = resolve; });
	const positionRevisions = new Map();  // position_id -> position_revision (chaîne)

	// Aucune migration historique (localStorage -> /api/user/...) et aucun
	// cache de portefeuille d'une session précédente : la source de vérité est
	// F2. Ces deux réglages précèdent le script web-v2.
	localStorage.setItem('oryx_migrated_v1', 'true');
	localStorage.removeItem('oryx_v2_portfolio');

	function json(status, body) {
		return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
	}

	function refuse(method, path, reason) {
		refused.push({ method, path, reason });
		return json(200, { success: false, error: UNAVAILABLE });
	}

	function newUuid() {
		return crypto.randomUUID();
	}

	function loadReservations() {
		try {
			const parsed = JSON.parse(localStorage.getItem(RESERVATIONS_KEY) || '{}');
			return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
		} catch (e) {
			return {};
		}
	}

	function saveReservations(map) {
		if (Object.keys(map).length) localStorage.setItem(RESERVATIONS_KEY, JSON.stringify(map));
		else localStorage.removeItem(RESERVATIONS_KEY);
	}

	// -----------------------------------------------------------------------
	// Transport F2
	// -----------------------------------------------------------------------
	async function bootstrapCsrf() {
		const res = await realFetch(AUTH + '/csrf/bootstrap', { method: 'GET', credentials: 'same-origin', cache: 'no-store' });
		const data = await res.json().catch(() => null);
		if (!res.ok || !data || typeof data.csrf_token !== 'string') throw new Error('csrf_bootstrap_failed');
		csrfToken = data.csrf_token;
	}

	// Requête F2. Mutation : X-Oryx-CSRF ; /api/v2 : X-Oryx-Generation-Id.
	// Un 403 csrf_invalid renouvelle le jeton et renvoie UNE fois la même
	// requête (mêmes en-têtes d'opération : idempotence préservée).
	async function f2(method, path, { body = undefined, headers = {} } = {}) {
		const mutation = method !== 'GET';
		for (let attempt = 0; attempt < 2; attempt++) {
			const h = Object.assign({}, headers);
			if (mutation) {
				if (!csrfToken) await bootstrapCsrf();
				h['X-Oryx-CSRF'] = csrfToken;
			}
			if (path.startsWith(V2 + '/')) {
				if (!generationId) return { status: 401, data: { error: 'session_invalid' } };
				h['X-Oryx-Generation-Id'] = generationId;
			}
			const init = { method, headers: h, credentials: 'same-origin', cache: 'no-store' };
			if (body !== undefined) {
				h['Content-Type'] = 'application/json';
				init.body = JSON.stringify(body);
			}
			const res = await realFetch(path, init);
			const data = await res.json().catch(() => null);
			trace.push({ method, path: path.split('?')[0], status: res.status });
			if (mutation && res.status === 403 && data && data.error === 'csrf_invalid' && attempt === 0) {
				csrfToken = null;
				continue;
			}
			if (res.status === 401 && path.startsWith(V2 + '/')) sessionLost();
			if (res.status === 403 && data && data.error === 'identity_link_required') showPanel('link');
			return { status: res.status, data };
		}
	}

	// -----------------------------------------------------------------------
	// Authentification F2
	// -----------------------------------------------------------------------
	function setGeneration(value) {
		generationId = value;
		if (value) localStorage.setItem(GENERATION_KEY, value);
		else localStorage.removeItem(GENERATION_KEY);
	}

	async function resolveSession() {
		const r = await f2('POST', AUTH + '/session/resolve', { body: { generation_id: generationId } });
		if (r.status === 200 && r.data && r.data.status === 'active' && typeof r.data.generation_id === 'string') {
			setGeneration(r.data.generation_id);
			return true;
		}
		setGeneration(null);
		return false;
	}

	async function loadProfile() {
		const r = await f2('GET', V2 + '/me');
		if (r.status === 200) {
			profile = r.data;
			return 'ok';
		}
		if (r.status === 403 && r.data && r.data.error === 'identity_link_required') return 'link';
		return 'login';
	}

	async function enter() {
		const outcome = await loadProfile();
		if (outcome === 'ok') return becomeReady();
		showPanel(outcome);
	}

	function becomeReady() {
		hidePanel();
		localStorage.setItem('oryx_level', profile.level);
		document.querySelectorAll('.level-btn').forEach(b => b.classList.toggle('active', b.dataset.level === profile.level));
		sessionBar(true);
		if (!isReady) {
			isReady = true;
			releaseReady();
		}
	}

	function sessionLost() {
		if (!isReady) return;
		setGeneration(null);
		sessionBar(false);
		showPanel('login', 'Session expirée ou révoquée : reconnecte-toi.');
	}

	const AUTH_MESSAGES = {
		rate_limited: 'Trop de demandes : patiente au moins une minute avant un nouvel envoi de code.',
		code_incorrect: 'Code incorrect.',
		code_expired: 'Code expiré : demande un nouveau code.',
		invalid_request: 'Saisie invalide.',
		session_invalid: 'Session invalide : reconnecte-toi.',
		csrf_invalid: 'Protection CSRF : recharge la page.',
		origin_refused: 'Origine refusée.',
	};
	function authError(r) {
		const code = r && r.data && r.data.error;
		return AUTH_MESSAGES[code] || ('Opération refusée' + (code ? ' (' + code + ')' : '') + '.');
	}

	let pending = {};  // sélecteurs non secrets de l'opération en cours

	async function activateInvitation(token) {
		let r = await f2('POST', AUTH + '/invitation/begin', { body: { token } });
		if (r.status !== 202 || !r.data || r.data.status !== 'activation_started') return message(authError(r));
		r = await f2('POST', AUTH + '/invitation/complete', { body: { operation_id: r.data.operation_id, candidate_id: r.data.candidate_id } });
		if (r.status !== 200 || !r.data || typeof r.data.generation_id !== 'string') return message(authError(r));
		setGeneration(r.data.generation_id);
		if (!(await resolveSession())) return message('Session non confirmée.');
		return enter();
	}

	async function startLink(email) {
		const r = await f2('POST', AUTH + '/email-link/start', { body: { generation_id: generationId, email } });
		if ((r.status !== 202 && r.status !== 200) || !r.data || typeof r.data.operation_id !== 'string') return message(authError(r));
		pending = { link: r.data.operation_id };
		showPanel('link-code');
	}

	async function verifyLink(code) {
		const r = await f2('POST', AUTH + '/email-link/verify', { body: { generation_id: generationId, operation_id: pending.link, code } });
		if (r.status !== 200 || !r.data || r.data.status !== 'email_linked') return message(authError(r));
		pending = {};
		return enter();
	}

	async function startSignIn(email) {
		const r = await f2('POST', AUTH + '/sign-in/start', { body: { email } });
		if (r.status !== 202 || !r.data || r.data.status !== 'code_sent') return message(authError(r));
		pending = { operation_id: r.data.operation_id, candidate_id: r.data.candidate_id };
		showPanel('sign-in-code');
	}

	async function verifySignIn(code) {
		const r = await f2('POST', AUTH + '/sign-in/verify', { body: { operation_id: pending.operation_id, candidate_id: pending.candidate_id, code } });
		if (r.status !== 200 || !r.data || r.data.status !== 'authenticated' || typeof r.data.generation_id !== 'string') return message(authError(r));
		pending = {};
		setGeneration(r.data.generation_id);
		if (!(await resolveSession())) return message('Session non confirmée.');
		return enter();
	}

	async function logout() {
		if (generationId) await f2('POST', AUTH + '/logout', { body: { generation_id: generationId } }).catch(() => null);
		setGeneration(null);
		// Aucun état d'un utilisateur ne survit à sa déconnexion dans ce navigateur.
		for (const storage of [localStorage, sessionStorage]) {
			for (const key of Object.keys(storage)) if (key.startsWith('oryx_')) storage.removeItem(key);
		}
		location.reload();
	}

	// -----------------------------------------------------------------------
	// Interface d'authentification (panneau superposé, styles f2-adapter.css)
	// -----------------------------------------------------------------------
	const panel = document.createElement('div');
	panel.id = 'oryx-demo-f2-auth';
	panel.setAttribute('role', 'dialog');
	panel.setAttribute('aria-label', 'Connexion Oryx (démonstration F2)');
	const bar = document.createElement('div');
	bar.id = 'oryx-demo-f2-bar';

	function el(tag, attrs = {}, text = null) {
		const node = document.createElement(tag);
		for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
		if (text !== null) node.textContent = text;
		return node;
	}

	function form(id, fields, label, onSubmit) {
		const f = el('form', { id, autocomplete: 'off' });
		for (const [name, type, placeholder] of fields) {
			f.appendChild(el('input', { name, type, placeholder, required: 'required', autocomplete: 'off', spellcheck: 'false' }));
		}
		f.appendChild(el('button', { type: 'submit', class: 'portfolio-add-btn' }, label));
		f.addEventListener('submit', async (e) => {
			e.preventDefault();
			const values = {};
			for (const input of f.querySelectorAll('input')) {
				values[input.name] = input.value.trim();
				if (input.type === 'password') input.value = '';  // jeton et code jamais conservés
			}
			const button = f.querySelector('button');
			button.disabled = true;
			try {
				await onSubmit(values);
			} catch (err) {
				message('Erreur réseau : réessaie.');
			} finally {
				button.disabled = false;
			}
		});
		return f;
	}

	function message(text) {
		const box = panel.querySelector('.oryx-demo-f2-message');
		if (box) box.textContent = text || '';
	}

	function showPanel(mode, note = '') {
		panel.textContent = '';
		const card = el('div', { class: 'oryx-demo-f2-card' });
		card.appendChild(el('div', { class: 'oryx-demo-f2-badge' }, 'Démonstration F2 isolée — données fictives'));
		card.appendChild(el('h2', { class: 'serif' }, 'Oryx'));
		if (mode === 'login') {
			card.appendChild(el('h3', {}, 'Activer une invitation'));
			const inv = form('oryx-demo-f2-invitation', [['token', 'password', "Jeton d'invitation"]], 'Activer', v => activateInvitation(v.token));
			const fragmentToken = takeInvitationFragment();
			if (fragmentToken) inv.querySelector('input').value = fragmentToken;
			card.appendChild(inv);
			card.appendChild(el('h3', {}, 'Se connecter'));
			card.appendChild(form('oryx-demo-f2-sign-in', [['email', 'email', 'Adresse e-mail']], 'Recevoir un code', v => startSignIn(v.email)));
		} else if (mode === 'sign-in-code') {
			card.appendChild(el('h3', {}, 'Code reçu par e-mail'));
			card.appendChild(form('oryx-demo-f2-sign-in-code', [['code', 'password', 'Code à usage unique']], 'Se connecter', v => verifySignIn(v.code)));
		} else if (mode === 'link') {
			card.appendChild(el('h3', {}, 'Lier ton adresse e-mail'));
			card.appendChild(el('p', {}, 'Ton profil est activé. Lie ton adresse e-mail pour pouvoir te reconnecter.'));
			card.appendChild(form('oryx-demo-f2-link', [['email', 'email', 'Adresse e-mail']], 'Recevoir un code', v => startLink(v.email)));
		} else if (mode === 'link-code') {
			card.appendChild(el('h3', {}, 'Code reçu par e-mail'));
			card.appendChild(form('oryx-demo-f2-link-code', [['code', 'password', 'Code à usage unique']], 'Lier', v => verifyLink(v.code)));
		}
		card.appendChild(el('p', { class: 'oryx-demo-f2-message', role: 'status' }, note));
		panel.appendChild(card);
		panel.dataset.mode = mode;
		panel.classList.add('visible');
	}

	function hidePanel() {
		panel.classList.remove('visible');
		panel.dataset.mode = 'ready';
		panel.textContent = '';
	}

	function sessionBar(visible) {
		bar.textContent = '';
		bar.classList.toggle('visible', visible);
		if (!visible) return;
		bar.appendChild(el('span', {}, 'Démonstration F2 — connecté·e'));
		const out = el('button', { type: 'button', id: 'oryx-demo-f2-logout' }, 'Déconnexion');
		out.addEventListener('click', () => { out.disabled = true; logout(); });
		bar.appendChild(out);
	}

	// Jeton d'invitation transmis par le fragment (#invitation=...) : jamais
	// envoyé au serveur dans une URL, retiré de l'historique aussitôt lu.
	let fragmentConsumed = false;
	function takeInvitationFragment() {
		if (fragmentConsumed) return null;
		fragmentConsumed = true;
		const match = /^#invitation=([A-Za-z0-9_-]+)$/.exec(location.hash);
		if (location.hash) history.replaceState(null, '', location.pathname);
		return match ? match[1] : null;
	}

	// -----------------------------------------------------------------------
	// Traduction des appels historiques de web-v2 vers F2
	// -----------------------------------------------------------------------
	const num = (v) => (v === null || v === undefined || v === '' ? null : Number(v));
	const decimal = (v) => (v === null || v === undefined || (typeof v === 'number' && isNaN(v)) ? null : String(v));

	function legacyPosition(view) {
		positionRevisions.set(String(view.position_id), view.position_revision);
		return { id: view.position_id, ticker: view.ticker, quantite: num(view.quantity), prixAchat: num(view.purchase_price),
			cible: num(view.target_percent), enveloppe: view.envelope };
	}

	function positionBody(body) {
		return { ticker: String(body.ticker || ''), quantity: decimal(body.quantity), purchase_price: decimal(body.purchase_price),
			target_percent: decimal(body.target_percent), envelope: body.envelope || null };
	}

	async function listPositions() {
		const r = await f2('GET', V2 + '/me/portfolio');
		if (r.status !== 200 || !r.data || !Array.isArray(r.data.positions)) return null;
		return r.data.positions.map(legacyPosition);
	}

	// Après toute mutation (réussie ou non) : l'affichage est réaligné sur F2,
	// jamais sur une position créée localement par le repli historique.
	async function resyncPortfolio() {
		const positions = await listPositions();
		if (positions === null) return;
		portfolioPositions = positions;  // eslint-disable-line no-undef -- état global de web-v2
		localStorage.removeItem('oryx_v2_portfolio');
		renderPortfolio();  // eslint-disable-line no-undef
	}

	// Mutation idempotente : même X-Oryx-Operation-Id pour un renvoi réseau.
	async function portfolioMutation(method, path, body, revision) {
		const headers = { 'X-Oryx-Operation-Id': newUuid() };
		if (revision !== undefined) headers['X-Oryx-Expected-Revision'] = revision;
		let lastError = null;
		for (let attempt = 0; attempt < 2; attempt++) {
			try {
				return await f2(method, path, { body, headers });
			} catch (err) {
				lastError = err;
			}
		}
		throw lastError;
	}

	async function userState() {
		await ready;
		const outcome = await loadProfile();
		if (outcome !== 'ok') return json(401, { detail: 'session_invalid' });
		const portfolio = await listPositions();
		return json(200, { level: profile.level, portfolio: portfolio || [] });
	}

	async function setLevel(body, beforeReady) {
		await ready;
		// Niveau poussé au chargement, avant la connexion : le niveau F2 du
		// profil fait foi (aucun écrasement par une valeur locale).
		if (beforeReady || !profile || body.level === profile.level) return json(200, { level: profile && profile.level });
		for (let attempt = 0; attempt < 2; attempt++) {
			const r = await f2('PUT', V2 + '/me/level', { body: { level: body.level, expected_revision: profile.level_revision } });
			if (r.status === 200) {
				profile = r.data;
				return json(200, { level: profile.level });
			}
			if (r.status !== 409 || (await loadProfile()) !== 'ok') return json(r.status, { detail: r.data });
		}
		return json(409, { detail: { error: 'level_revision_conflict' } });
	}

	async function createPosition(body) {
		await ready;
		const r = await portfolioMutation('POST', V2 + '/me/portfolio', positionBody(body));
		setTimeout(resyncPortfolio, 0);
		if (r.status === 201 && r.data && r.data.position) return json(201, legacyPosition(r.data.position));
		return json(r.status, { detail: r.data });
	}

	async function replacePosition(id, body) {
		await ready;
		const r = await portfolioMutation('PUT', `${V2}/me/portfolio/${id}`, positionBody(body), positionRevisions.get(id) || '0');
		setTimeout(resyncPortfolio, 0);
		return json(r.status, r.status === 200 ? legacyPosition(r.data.position) : { detail: r.data });
	}

	async function deletePosition(id) {
		await ready;
		const r = await portfolioMutation('DELETE', `${V2}/me/portfolio/${id}`, undefined, positionRevisions.get(id) || '0');
		setTimeout(resyncPortfolio, 0);
		return json(r.status, { detail: r.data });
	}

	const DECRYPTAGE_MESSAGES = {
		instrument_unavailable: 'Entreprise non identifiée : saisis son ticker exact ou son nom exact (ex. Orexia Systemes SA).',
		rate_limited: 'Trop de demandes : réessaie dans quelques instants.',
		temporarily_unavailable: 'Service momentanément indisponible : réessaie.',
	};

	async function decryptageTurn(body) {
		await ready;
		const turnBody = { conversation_key: body.conversation_key, client_turn_id: body.client_turn_id, ticker_input: body.ticker,
			question: body.question || '', context: body.context || '', last_method_id: body.last_method_id || null };
		let r = null;
		for (let attempt = 0; attempt < TURN_ACCEPTED_RETRIES; attempt++) {
			r = await f2('POST', V2 + '/me/decryptage/turns', { body: turnBody });
			if (r.status !== 202) break;  // 202 : renvoyer la MÊME intention
			await new Promise(resolve => setTimeout(resolve, TURN_ACCEPTED_DELAY_MS));
		}
		if (r.status === 200 && r.data && r.data.payload && typeof r.data.reservation_id === 'string') {
			const reservations = loadReservations();
			reservations[r.data.assistant_turn_id] = r.data.reservation_id;
			saveReservations(reservations);
			return json(200, Object.assign({}, r.data.payload, { assistant_turn_id: r.data.assistant_turn_id, delivery_status: r.data.delivery_status }));
		}
		const code = r && r.data && r.data.error;
		if (DECRYPTAGE_MESSAGES[code]) return json(200, { success: false, error: DECRYPTAGE_MESSAGES[code] });
		if (r.status === 202) return json(200, { success: false, error: 'Réponse encore en préparation : renvoie ton message.' });
		return json(r.status, { detail: { error: code || 'refused', retryable: false } });
	}

	async function deliveryAck(assistantTurnId, body) {
		await ready;
		const reservations = loadReservations();
		const reservationId = reservations[assistantTurnId];
		if (!reservationId) return json(409, { detail: { error: 'reservation_unknown', retryable: false } });
		const r = await f2('POST', V2 + '/me/decryptage/ack', { body: { reservation_id: reservationId, conversation_key: body.conversation_key, assistant_turn_id: assistantTurnId } });
		if (r.status === 200 && r.data && r.data.delivery_status === 'delivered') {
			delete reservations[assistantTurnId];
			saveReservations(reservations);
		}
		return json(r.status, r.data || {});
	}

	async function theses() {
		await ready;
		const r = await f2('GET', V2 + '/me/analysis-overview');
		if (r.status !== 200 || !r.data || !Array.isArray(r.data.entries)) return json(r.status, { detail: r.data });
		const items = [];
		for (const entry of r.data.entries) {
			const item = { ticker: entry.ticker, current_step: entry.current_step, updated_at: entry.updated_at, theses: [] };
			if (entry.state !== 'in_progress' && entry.latest_thesis_id !== null) {
				const t = await f2('GET', `${V2}/me/theses/${entry.latest_thesis_id}`);
				if (t.status === 200 && t.data) item.theses = [{ text: t.data.thesis_text, created_at: t.data.created_at }];
				item.current_step = 'swot_final';
			}
			items.push(item);
		}
		return json(200, items);
	}

	// Recherche : AUCUNE route F2 de recherche ni de cotation. La vue
	// Recherche interroge LOCALEMENT le catalogue fictif de la démonstration
	// (aucune requête réseau, aucun cours : prix « — ») ; l'entreprise est
	// ensuite identifiée par F2 lui-même au premier tour Décrypter (ticker ou
	// nom exact, core.authz_f2.decryptage_instrument).
	function catalogueSearch(query) {
		const q = query.trim().toLowerCase();
		const company = DEMO_COMPANIES.find(c => c.ticker.toLowerCase() === q)
			|| (q.length >= 3 ? DEMO_COMPANIES.find(c => c.name.toLowerCase().includes(q)) : undefined);
		if (!company) {
			return json(200, { success: false, error: 'Aucune entreprise fictive de la démonstration ne correspond. Essaie : '
				+ DEMO_COMPANIES.map(c => c.name + ' (' + c.ticker + ')').join(', ') + '.' });
		}
		return json(200, { success: true, ticker: company.ticker, name: company.name, type: 'stock', currency: 'EUR',
			price: null, change_percent: null, previous_close: null, open: null, volume: null, day_high: null, day_low: null });
	}

	const ROUTES = [
		['GET', /^\/api\/user\/[^/]+$/, () => userState()],
		['PUT', /^\/api\/user\/[^/]+\/level$/, (m, body, beforeReady) => setLevel(body, beforeReady)],
		['POST', /^\/api\/user\/[^/]+\/portfolio$/, (m, body) => createPosition(body)],
		['PUT', /^\/api\/user\/[^/]+\/portfolio\/([1-9][0-9]{0,9})$/, (m, body) => replacePosition(m[1], body)],
		['DELETE', /^\/api\/user\/[^/]+\/portfolio\/([1-9][0-9]{0,9})$/, (m) => deletePosition(m[1])],
		['GET', /^\/api\/user\/[^/]+\/theses$/, () => theses()],
		['POST', /^\/decryptage$/, (m, body) => decryptageTurn(body)],
		['POST', /^\/api\/runtime\/assistant-deliveries\/([0-9a-f-]{36})\/ack$/, (m, body) => deliveryAck(m[1], body)],
	];

	window.fetch = async function (input, init = {}) {
		const url = new URL(typeof input === 'string' ? input : input.url, location.href);
		const method = (init.method || 'GET').toUpperCase();
		const path = url.pathname;
		if (url.origin !== location.origin) return refuse(method, path, 'external');
		const beforeReady = !isReady;
		if (method === 'GET' && path === '/web-v2/search') return catalogueSearch(url.searchParams.get('q') || '');
		for (const [routeMethod, pattern, handler] of ROUTES) {
			const match = method === routeMethod && !url.search ? pattern.exec(path) : null;
			if (!match) continue;
			let body = {};
			try {
				body = init.body ? JSON.parse(init.body) : {};
			} catch (e) {
				return json(400, { detail: 'invalid_request' });
			}
			return handler(match, body, beforeReady);
		}
		return refuse(method, path, 'not_connected_to_f2');
	};

	// -----------------------------------------------------------------------
	// Mise en place de l'interface (avant le script web-v2)
	// -----------------------------------------------------------------------
	function adaptInterface() {
		document.body.appendChild(panel);
		document.body.appendChild(bar);
		document.body.classList.add('oryx-demo-f2');
		// Sélection d'une entreprise fictive : puces Décrypter.
		const chips = document.getElementById('chips-decrypter');
		if (chips) {
			chips.textContent = '';
			for (const company of DEMO_COMPANIES) {
				chips.appendChild(el('button', { type: 'button', class: 'chip-btn', 'data-ticker': company.ticker }, company.name));
			}
		}
		const ticker = document.getElementById('ticker-decrypter');
		if (ticker) ticker.placeholder = 'Ticker ou nom exact';
		// Thèses : relues sur F2 à chaque ouverture de la vue (web-v2 ne les
		// lit qu'au chargement).
		const thesesTool = document.querySelector('.tool-item[data-tool="theses"]');
		if (thesesTool) thesesTool.addEventListener('click', () => { if (isReady) renderTheses(); });  // eslint-disable-line no-undef
		// Recherche -> sélection : bouton « Décrypter » sur la fiche d'une
		// entreprise fictive.
		const result = document.getElementById('search-result');
		if (result) {
			new MutationObserver(() => {
				const card = result.querySelector('.result-card');
				const tickerNode = card && card.querySelector('.ticker');
				if (!card || card.querySelector('.oryx-demo-f2-select')) return;
				const company = DEMO_COMPANIES.find(c => tickerNode && c.ticker === tickerNode.textContent);
				if (!company) return;
				card.appendChild(el('div', { class: 'meta' }, 'Cotation non disponible dans la démonstration (aucune donnée de marché réelle).'));
				const select = el('button', { type: 'button', class: 'portfolio-add-btn oryx-demo-f2-select' }, 'Décrypter cette entreprise');
				select.addEventListener('click', () => {
					document.getElementById('ticker-decrypter').value = company.ticker;
					showView('decrypter');  // eslint-disable-line no-undef -- fonction globale de web-v2
				});
				card.appendChild(select);
			}).observe(result, { childList: true, subtree: true });
		}
	}

	adaptInterface();
	// Le cache local historique du portefeuille (quantités, prix d'achat) n'a
	// pas lieu d'être : F2 est la seule source. savePortfolio est une fonction
	// globale du script web-v2, exécuté après cet adaptateur ; elle est
	// remplacée une fois ce script chargé.
	document.addEventListener('DOMContentLoaded', () => {
		window.savePortfolio = function () { localStorage.removeItem('oryx_v2_portfolio'); };
		localStorage.removeItem('oryx_v2_portfolio');
	});
	window.__oryxDemoF2 = Object.freeze({
		refused, trace, companies: DEMO_COMPANIES, ready,
		isReady: () => isReady,
	});

	(async () => {
		try {
			if (generationId && (await resolveSession())) return enter();
		} catch (e) {}
		showPanel('login');
	})();
})();
