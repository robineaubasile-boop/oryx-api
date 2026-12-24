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
	// sessionStorage, le temps d'un rechargement : code NON secret du message
	// à afficher au retour sur le panneau de connexion (liste fermée).
	const NOTICE_KEY = 'oryx_demo_f2_notice';
	const NOTICES = {
		logged_out: 'Déconnexion confirmée par F2.',
		session_lost: 'Session expirée ou révoquée : reconnecte-toi.',
		unreachable: 'F2 injoignable : session locale fermée, reconnecte-toi.',
	};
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
	// Positions telles que F2 les a confirmées (liste relue ou réponse de
	// mutation confirmée) : SEULE source de l'affichage du portefeuille.
	let confirmedPositions = [];
	let restarting = false;

	// Tout l'état navigateur de l'interface (clés oryx_*, dont les clés
	// historiques de web-v2 : conversations, outbox d'ACK, niveau...).
	function purgeUserState() {
		for (const storage of [localStorage, sessionStorage]) {
			for (const key of Object.keys(storage)) if (key.startsWith('oryx_')) storage.removeItem(key);
		}
	}

	// Fin de session côté navigateur : purge, puis rechargement complet (aucun
	// état en mémoire de web-v2 ne survit : DOM, conversations, portefeuille).
	function restart(noticeCode) {
		if (restarting) return;
		restarting = true;
		purgeUserState();
		if (NOTICES[noticeCode]) sessionStorage.setItem(NOTICE_KEY, noticeCode);
		location.reload();
	}

	const startNotice = NOTICES[sessionStorage.getItem(NOTICE_KEY)] || '';
	sessionStorage.removeItem(NOTICE_KEY);
	// Sans session : aucun reste d'un utilisateur précédent n'est laissé au
	// script web-v2, qui s'exécute juste après.
	if (!generationId) purgeUserState();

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
			// Une autre identité derrière la même page : perte de session.
			if (profile && r.data && r.data.user_id !== profile.user_id) {
				sessionLost();
				return 'login';
			}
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
		restart('session_lost');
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

	// Déconnexion : réussie SEULEMENT sur 200 {"status": "logged_out"}.
	// 401 : F2 ne reconnaît aucune session valide (jamais présenté comme une
	// déconnexion réussie). Tout autre résultat : la session reste active,
	// rien n'est effacé, l'utilisateur est prévenu et peut réessayer.
	async function logout() {
		let r = null;
		try {
			r = await f2('POST', AUTH + '/logout', { body: { generation_id: generationId } });
		} catch (e) {}
		if (r && r.status === 200 && r.data && r.data.status === 'logged_out') {
			restart('logged_out');
			return true;
		}
		if (r && r.status === 401) {
			restart('session_lost');
			return true;
		}
		notify('Déconnexion non confirmée par F2 : ta session reste active. Réessaie.');
		return false;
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
	// Avertissement hors panneau (déconnexion ou portefeuille non confirmés).
	const notice = document.createElement('div');
	notice.id = 'oryx-demo-f2-notice';
	notice.setAttribute('role', 'alert');

	function notify(text) {
		notice.textContent = text || '';
	}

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
		out.addEventListener('click', async () => {
			out.disabled = true;
			notify('');
			if (!(await logout())) out.disabled = false;
		});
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
		confirmedPositions = r.data.positions.map(legacyPosition);
		return confirmedPositions;
	}

	// web-v2 modifie son tableau global portfolioPositions de lui-même (ajout
	// local, modification en place, retrait) AVANT de l'afficher, quel que
	// soit le résultat serveur. L'adaptateur le remplace par une copie de
	// l'état confirmé par F2 (appelé par savePortfolio, remplacé ci-dessous).
	function showConfirmedPortfolio() {
		portfolioPositions = confirmedPositions.map(p => Object.assign({}, p));  // eslint-disable-line no-undef -- état global de web-v2
		localStorage.removeItem('oryx_v2_portfolio');
	}

	// Après toute mutation : relecture F2 ; en cas d'échec, l'état confirmé
	// précédent reste affiché (jamais une valeur locale).
	async function resyncPortfolio() {
		try {
			await listPositions();
		} catch (e) {}
		showConfirmedPortfolio();
		renderPortfolio();  // eslint-disable-line no-undef
	}

	const PORTFOLIO_NOT_CONFIRMED = 'Position non enregistrée : F2 n\'a pas confirmé l\'opération. Le portefeuille affiché est celui enregistré dans F2.';

	// Mutation idempotente : même X-Oryx-Operation-Id pour un renvoi réseau.
	// Jamais d'exception vers web-v2 (son repli créerait une position locale).
	async function portfolioMutation(method, path, body, revision) {
		const headers = { 'X-Oryx-Operation-Id': newUuid() };
		if (revision !== undefined) headers['X-Oryx-Expected-Revision'] = revision;
		for (let attempt = 0; attempt < 2; attempt++) {
			try {
				return await f2(method, path, { body, headers });
			} catch (err) {}
		}
		return { status: 503, data: { error: 'network_error' } };
	}

	function confirmed(r, status, outcome) {
		return r.status === status && r.data && r.data.outcome === outcome;
	}

	function afterMutation(ok, r) {
		notify(ok ? '' : PORTFOLIO_NOT_CONFIRMED);
		setTimeout(resyncPortfolio, 0);
		return ok ? null : json(r.status >= 400 ? r.status : 503, { detail: r.data });
	}

	async function userState() {
		await ready;
		const outcome = await loadProfile();
		if (outcome !== 'ok') return json(401, { detail: 'session_invalid' });
		const portfolio = await listPositions();
		if (portfolio === null) notify('Portefeuille indisponible : F2 n\'a pas répondu.');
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
		const ok = confirmed(r, 201, 'created') && !!r.data.position;
		if (ok) {
			const created = legacyPosition(r.data.position);
			confirmedPositions = confirmedPositions.filter(p => String(p.id) !== String(created.id)).concat([created]);
		}
		return afterMutation(ok, r) || json(201, legacyPosition(r.data.position));
	}

	async function replacePosition(id, body) {
		await ready;
		const r = await portfolioMutation('PUT', `${V2}/me/portfolio/${id}`, positionBody(body), positionRevisions.get(id) || '0');
		const ok = confirmed(r, 200, 'replaced') && !!r.data.position;
		if (ok) {
			const replaced = legacyPosition(r.data.position);
			confirmedPositions = confirmedPositions.map(p => (String(p.id) === String(replaced.id) ? replaced : p));
		}
		return afterMutation(ok, r) || json(200, legacyPosition(r.data.position));
	}

	async function deletePosition(id) {
		await ready;
		const r = await portfolioMutation('DELETE', `${V2}/me/portfolio/${id}`, undefined, positionRevisions.get(id) || '0');
		const ok = confirmed(r, 200, 'deleted');
		if (ok) confirmedPositions = confirmedPositions.filter(p => String(p.id) !== String(id));
		return afterMutation(ok, r) || json(200, { outcome: 'deleted' });
	}

	const DECRYPTAGE_MESSAGES = {
		instrument_unavailable: 'Entreprise non identifiée : saisis son ticker exact ou son nom exact (ex. Orexia Systemes SA).',
		rate_limited: 'Trop de demandes : réessaie dans quelques instants.',
		temporarily_unavailable: 'Service momentanément indisponible : réessaie.',
	};

	async function decryptageTurn(body) {
		await ready;
		await settleConversationDisplay();  // aide Éducation ou Coach affichée : confirmée avant ce tour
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

	// J3-D2, J3-E — Éducation et Coach (J3-F : Portefeuille, plus bas). web-v2 envoie les deux à /web-chat, avec un
	// session_id propre à chaque vue : c'est lui, jamais le texte du message, qui
	// choisit la route F2. Une session inconnue est refusée localement.
	// L'historique (texte des échanges) reste en mémoire dans cette page, au
	// format du contexte historique (du plus récent au plus ancien).
	const CONVERSATION_VIEWS = ['education', 'coach'];
	// J3-F — rapport Portefeuille et réponses qui le suivent : même contrat, même
	// accusé d'affichage ; seul l'élément attendu diffère (voir awaitDisplay).
	const REPORT_VIEW = 'portfolio-analysis';
	const PORTFOLIO_REPORT = 'Analyse mon portefeuille comme un ensemble.';
	const CONVERSATION_MAX_ENTRIES = 12;
	const CONVERSATION_CONTEXT_MAX_BYTES = 32000;  // borne serveur : 32 Kio
	const conversations = new Map();  // session_id -> { view, history: [{ role, text }] }
	const CONVERSATION_MESSAGES = {
		provider_unavailable: "Je n'ai pas réussi à générer une réponse, réessaie dans quelques instants.",
		capacity_unavailable: 'Service momentanément occupé : réessaie.',
		temporarily_unavailable: 'Service momentanément indisponible : réessaie.',
		invalid_request: 'Message vide ou trop long.',
	};

	function noteConversationSessions() {
		for (const view of CONVERSATION_VIEWS) {
			const id = localStorage.getItem('oryx_v2_session_' + view);
			if (id && !conversations.has(id)) conversations.set(id, { view, history: [] });
		}
	}

	function conversationContext(history) {
		const lines = history.map(entry => `[${entry.role}] ${entry.text}`).reverse();
		while (new Blob([lines.join('\n')]).size > CONVERSATION_CONTEXT_MAX_BYTES) lines.pop();
		return lines.join('\n');
	}

	// J3-D3 — accusé d'affichage. Chaque réponse reçue attend SON élément :
	// un message assistant inséré par web-v2 dans la vue de CETTE surface, dont le rendu
	// est exactement celui de cette réponse. Un élément confirme une livraison au
	// plus, jamais un nombre de messages. Deux réponses au même rendu attendues
	// ensemble sont indiscernables : aucune n'est confirmée. Sans élément dans le
	// délai, ou si l'ACK se perd (rechargement, panne), la réponse reste
	// « pending » : le serveur exclut alors les productions suivantes de
	// l'évaluation, sans rien supposer.
	const DISPLAY_TIMEOUT_MS = 2000;
	const awaitingDisplay = new Set();  // { view, html, delivery, ambiguous, settle } : reçues, pas encore insérées
	const displayedReplies = [];      // livraisons insérées, ACK pas encore accepté
	let conversationFlush = Promise.resolve();

	function onConversationMessages(view, records) {
		for (const record of records) {
			for (const node of record.addedNodes) {
				if (node.nodeType !== 1 || !node.matches('.msg.assistant, .portfolio-analysis')) continue;
				for (const entry of [...awaitingDisplay]) {
					if (entry.view === view && entry.html === node.innerHTML) entry.settle(!entry.ambiguous);
				}
			}
		}
	}

	// Rendu exact de web-v2 pour un message Éducation ou Coach.
	function chatHtml(view, response) {
		const rendered = el('div');
		rendered.innerHTML = formatChatMessage(response);  // eslint-disable-line no-undef -- fonction globale de web-v2
		rendered.appendChild(el('span', { class: 'route-tag' }, '/' + view));
		return rendered.innerHTML;
	}

	// À appeler AVANT de rendre la réponse à web-v2.
	function awaitDisplay(view, markup, delivery) {
		const normalized = el('div');
		normalized.innerHTML = markup;  // même normalisation que l'élément inséré
		const entry = { view, html: normalized.innerHTML, delivery, ambiguous: false };
		for (const other of awaitingDisplay) {
			if (other.view === view && other.html === entry.html) other.ambiguous = entry.ambiguous = true;
		}
		entry.settled = new Promise(resolve => {
			const timer = setTimeout(() => entry.settle(false), DISPLAY_TIMEOUT_MS);
			entry.settle = (shown) => {
				clearTimeout(timer);
				awaitingDisplay.delete(entry);
				if (shown) displayedReplies.push({ view, delivery });
				resolve();
			};
		});
		awaitingDisplay.add(entry);
		entry.settled.then(flushConversationAcks).catch(() => {});  // réessayé avant le tour suivant
	}

	// Un envoi à la fois : jamais deux ACK simultanés de la même livraison.
	function flushConversationAcks() {
		conversationFlush = conversationFlush.catch(() => {}).then(async () => {
			for (const shown of [...displayedReplies]) {
				const r = await f2('POST', `${V2}/me/${shown.view}/ack`, { body: shown.delivery });
				if (r.status === 200 || r.status === 404) displayedReplies.splice(displayedReplies.indexOf(shown), 1);
			}
		});
		return conversationFlush;
	}

	// Avant tout tour suivant : affichages en cours constatés, puis confirmés.
	async function settleConversationDisplay() {
		await Promise.all([...awaitingDisplay].map(entry => entry.settled));
		await flushConversationAcks();
	}

	// Un tour F2 d'Éducation, de Coach ou de Portefeuille. Rend la réponse, ou l'erreur à afficher.
	async function converse(view, key, history, question, markup) {
		await settleConversationDisplay();
		const r = await f2('POST', `${V2}/me/${view}/turns`, { body: { conversation_key: key,
			client_turn_id: crypto.randomUUID(), question, context: conversationContext(history) } });
		if (r.status === 200 && r.data && typeof r.data.response === 'string') {
			awaitDisplay(view, markup(r.data.response), { conversation_key: key, assistant_turn_id: r.data.assistant_turn_id });
			history.push({ role: 'USER', text: question }, { role: 'ASSISTANT', text: r.data.response });
			history.splice(0, Math.max(0, history.length - CONVERSATION_MAX_ENTRIES));
			return { response: r.data.response };
		}
		const code = r.data && r.data.error;
		return { error: CONVERSATION_MESSAGES[code] || 'Demande refusée' + (code ? ' (' + code + ')' : '') + '.' };
	}

	async function webChat(path, body) {
		noteConversationSessions();  // « Nouvelle conversation » : nouvel identifiant
		const conversation = conversations.get(body.session_id);
		if (!conversation) return refuse('POST', path, 'not_connected_to_f2');
		const { view, history } = conversation;
		await ready;
		// Niveau local ignoré : F2 lit celui du profil.
		const turn = await converse(view, body.session_id, history, String(body.message || ''), text => chatHtml(view, text));
		return json(200, turn.error ? { success: false, error: turn.error }
			: { success: true, response: turn.response, route_used: view, ticker: null });
	}

	// J3-F — bouton « Analyser mon portefeuille ». Le résumé que web-v2 calcule est
	// IGNORÉ : F2 relit lui-même les positions, les thèses et les cours. Un rapport
	// ouvre une conversation ; y répondre est facultatif.
	let reportConversation = null;  // { key, history }

	async function portfolioReport() {
		await ready;
		const conversation = { key: 'conv-portefeuille-' + newUuid(), history: [] };
		const turn = await converse(REPORT_VIEW, conversation.key, conversation.history, PORTFOLIO_REPORT,
			text => formatPortfolioAnalysis(text));  // eslint-disable-line no-undef -- fonction globale de web-v2
		if (turn.error) return json(200, { success: false, error: turn.error });
		reportConversation = conversation;
		return json(200, { success: true, response: turn.response });
	}

	// Une réponse qui pose une nouvelle question rappelle les faits, au format du rapport.
	function exchangeHtml(text) {
		return text.startsWith('SITUATION\n') ? formatPortfolioAnalysis(text) : formatChatMessage(text);  // eslint-disable-line no-undef -- échappent le texte
	}

	// Zone de réponse, posée sous le rapport une fois celui-ci affiché.
	function offerReply(report) {
		const conversation = reportConversation;
		if (!conversation || report.nextElementSibling) return;
		const exchange = el('div', { id: 'oryx-demo-f2-exchange' });
		const box = el('form', { autocomplete: 'off' });
		const input = el('textarea', { rows: '4', maxlength: '4000', 'aria-label': 'Ta réponse', placeholder: 'Ta réponse, si tu veux (facultatif)' });
		const send = el('button', { type: 'submit', class: 'portfolio-add-btn' }, 'Répondre');
		const say = (kind, text) => {
			const node = el('div', { class: 'msg ' + kind }, kind === 'assistant' ? null : text);
			if (kind === 'assistant') node.innerHTML = exchangeHtml(text);
			exchange.insertBefore(node, box);
		};
		box.append(input, send);
		box.addEventListener('submit', async (e) => {
			e.preventDefault();
			const question = input.value.trim();
			if (!question || send.disabled) return;
			send.disabled = true;
			try {
				const turn = await converse(REPORT_VIEW, conversation.key, conversation.history, question,
					exchangeHtml);
				say('user', question);
				say(turn.error ? 'system' : 'assistant', turn.error || turn.response);
				if (!turn.error) input.value = '';
			} catch (err) {
				say('system', 'Erreur réseau : réessaie.');
			} finally {
				send.disabled = false;
			}
		});
		exchange.appendChild(box);
		report.after(exchange);
	}

	// web-v2 additionne les valeurs connues et affiche « 0.00 € » quand aucun cours
	// n'existe : un total incomplet n'est pas un montant, il est dit indisponible.
	function correctUnknownTotal() {
		const total = document.querySelector('#portfolio-wrap .portfolio-summary-value');
		const unknown = portfolioPositions.some(p => !(portfolioQuotes[p.ticker] && portfolioQuotes[p.ticker].price != null));  // eslint-disable-line no-undef
		if (total && unknown && total.textContent !== TOTAL_UNAVAILABLE) total.textContent = TOTAL_UNAVAILABLE;
	}
	const TOTAL_UNAVAILABLE = 'indisponible (aucun cours dans cette vue)';

	function onPortfolioChange(records) {
		onConversationMessages(REPORT_VIEW, records);
		const report = document.querySelector('#pf-analysis-zone > .portfolio-analysis');
		if (report) offerReply(report);
		correctUnknownTotal();
	}

	// J3-G — progression pédagogique, dans la vue Profil. Stades, libellés et
	// périmètres viennent de F2 et sont affichés tels quels : rien n'est calculé,
	// compté ni conservé ici. Relue à chaque ouverture de la vue. Toute réponse
	// inattendue efface les cartes : jamais un profil vide à la place d'un refus.
	const PROGRESSION_NOTES = {
		without_stage: 'Oryx a examiné au moins une de tes réponses sur ce sujet, sans pouvoir établir un acquis.',
	};
	const PROGRESSION_SCOPES = {
		localized: 'Montré sur',
		mixed: 'Montré sur (et plus largement, sans point précis)',
		competency_only: 'Montré sur la compétence, sans point précis isolé.',
	};
	const PROGRESSION_UNAVAILABLE = 'Ta progression ne peut pas être affichée pour le moment. '
		+ 'Cela ne dit rien de tes compétences. Réessaie plus tard.';
	let progressionRequest = 0;

	function progressionCard(card) {
		const node = el('article', { class: 'oryx-demo-f2-skill', 'data-status': card.status });
		node.append(el('h4', {}, card.label), el('p', { class: 'oryx-demo-f2-stage' }, card.stage_label));
		const note = PROGRESSION_NOTES[card.status] || PROGRESSION_SCOPES[card.coverage];
		if (note) node.appendChild(el('p', {}, note));
		if (card.capabilities.length) {
			const list = el('ul');
			for (const label of card.capabilities) list.appendChild(el('li', {}, label));
			node.appendChild(list);
		}
		return node;
	}

	async function showProgression(zone) {
		const request = ++progressionRequest;
		const say = text => zone.replaceChildren(el('p', { role: 'status' }, text));
		say('Lecture de ta progression…');
		await ready;
		let cards = null;
		try {
			const r = await f2('GET', V2 + '/me/progression');
			if (r.status === 200 && r.data.competencies.length === 12) cards = r.data.competencies.map(progressionCard);
		} catch (e) {}
		if (request !== progressionRequest) return;  // une ouverture plus récente répond
		if (cards) zone.replaceChildren(...cards);
		else say(PROGRESSION_UNAVAILABLE);
	}

	function adaptProfile() {
		const view = document.querySelector('.view[data-view="profil"]');
		const levels = view && view.querySelector('.level-selector');
		if (!levels) return;
		levels.before(el('h3', { class: 'serif' }, 'Le niveau que tu déclares'));
		const section = el('section', { id: 'oryx-demo-f2-progression' });
		const zone = el('div', { 'aria-live': 'polite' });
		section.append(el('h3', { class: 'serif' }, "Ce qu'Oryx a observé"),
			el('p', {}, "D'après tes propres raisonnements, dans Décrypter, Éducation, Coach et Portefeuille. "
				+ 'Changer le niveau que tu déclares ne change rien ici.'), zone);
		levels.after(section);
		let shown = false;
		new MutationObserver(() => {
			const visible = view.classList.contains('visible');
			if (visible && !shown) showProgression(zone);
			shown = visible;
		}).observe(view, { attributes: true, attributeFilter: ['class'] });
		const hub = document.querySelector('.hub-card[data-hub="profil"] .hub-card-detail p');
		if (hub) hub.textContent = "Le niveau que tu déclares, et ce qu'Oryx a observé de tes raisonnements.";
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
		['POST', /^\/web-v2\/portfolio-analyze$/, () => portfolioReport()],
		['POST', /^\/web-chat$/, (m, body) => webChat(m[0], body)],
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
		for (const view of CONVERSATION_VIEWS) {
			const messages = document.getElementById('msgs-' + view);
			if (messages) new MutationObserver(records => onConversationMessages(view, records)).observe(messages, { childList: true });
		}
		const portfolio = document.getElementById('portfolio-wrap');
		if (portfolio) new MutationObserver(onPortfolioChange).observe(portfolio, { childList: true, subtree: true });
		adaptProfile();
		document.body.appendChild(panel);
		document.body.appendChild(bar);
		document.body.appendChild(notice);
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
		window.savePortfolio = showConfirmedPortfolio;
		noteConversationSessions();
		localStorage.removeItem('oryx_v2_portfolio');
	});
	window.__oryxDemoF2 = Object.freeze({
		refused, trace, companies: DEMO_COMPANIES, ready,
		isReady: () => isReady,
	});

	// Autre onglet : connexion, déconnexion ou perte de session (la
	// génération partagée change) -> rechargement de celui-ci, qui n'affiche
	// plus l'état de l'ancienne session. Pas de purge ici : l'autre onglet
	// est l'auteur du changement.
	window.addEventListener('storage', (e) => {
		if ((e.key === GENERATION_KEY || e.key === null) && e.newValue !== generationId && !restarting) {
			restarting = true;
			location.reload();
		}
	});

	(async () => {
		if (generationId) {
			try {
				if (await resolveSession()) return enter();
				return restart('session_lost');
			} catch (e) {
				return restart('unreachable');
			}
		}
		showPanel('login', startNotice);
	})();
})();
