// Démonstration isolée F2 (J2-B) — parcours complet dans un VRAI navigateur
// (Chromium, Playwright) sur l'interface web-v2 raccordée à F2.
//
//   ORYX_DEMO_STATE=... ORYX_DEMO_PORT=8443 node tests/demo_f2/web/browser_check.js
//
// Prérequis : serveur de démonstration démarré sur une base fraîche
// (tests/demo_f2/demo.sh up) ; module Node `playwright` disponible
// (outil local de vérification, hors dépendances du dépôt et de la CI).
//
// Le script joue l'utilisateur ET l'opérateur : il lit le jeton
// d'invitation (invitations.json) et les codes OTP « reçus » (boîte d'envoi
// simulée outbox.jsonl) dans le répertoire d'état, sans jamais les écrire
// dans sa sortie. TLS : seul le certificat local de la démonstration est
// accepté (empreinte SPKI épinglée), aucune désactivation générale.
//
// Sortie : une ligne JSON par contrôle (sans secret), puis un résumé ; code
// 0 si tous les contrôles passent. Captures d'écran : $ORYX_DEMO_SHOTS.
'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const STATE = process.env.ORYX_DEMO_STATE;
const PORT = process.env.ORYX_DEMO_PORT || '8443';
const ORIGIN = `https://localhost:${PORT}`;
const SHOTS = process.env.ORYX_DEMO_SHOTS || null;
const STEP_ANSWERS = [
	'Elle vend des logiciels de supervision industrielle à des usines, par abonnement.',
	'Ses clients ont des coûts de changement élevés : les données et les automatismes sont intégrés.',
	"Le chiffre d'affaires croît d'environ 12 % par an avec une marge opérationnelle de 21 %.",
	'Le prix me paraît raisonnable si la croissance se maintient au-dessus de 10 %.',
	'Un ralentissement industriel ou un concurrent cloud moins cher pourrait casser la thèse.',
];
const ISSUE_MIN_INTERVAL_MS = 61_000;
const LEGACY = [/^\/api\/user\//, /^\/decryptage$/, /^\/web-v2(\/|$)/, /^\/api\/runtime\//, /^\/web-chat$/, /^\/checklist$/,
	/^\/coach$/, /^\/education$/];
const ALLOWED = [/^\/demo-f2\//, /^\/api\/auth\/f2\//, /^\/api\/v2\//];

const results = [];
function check(name, ok, detail = {}) {
	results.push({ check: name, ok: !!ok, ...detail });
	console.log(JSON.stringify({ check: name, ok: !!ok, ...detail }));
	return ok;
}

function readJson(name) {
	return JSON.parse(fs.readFileSync(path.join(STATE, name), 'utf8'));
}

function latestCode(email) {
	const lines = fs.readFileSync(path.join(STATE, 'outbox.jsonl'), 'utf8').split('\n').filter(Boolean).map(JSON.parse);
	const mine = lines.filter(l => l.to === email);
	return mine.length ? mine[mine.length - 1].code : null;
}

async function waitForCode(email, previous) {
	for (let i = 0; i < 100; i++) {
		const code = fs.existsSync(path.join(STATE, 'outbox.jsonl')) ? latestCode(email) : null;
		if (code && code !== previous) return code;
		await new Promise(r => setTimeout(r, 100));
	}
	throw new Error('aucun code reçu');
}

function spkiPin() {
	const pem = fs.readFileSync(path.join(STATE, 'tls-cert.pem'), 'utf8');
	const spki = new crypto.X509Certificate(pem).publicKey.export({ type: 'spki', format: 'der' });
	return crypto.createHash('sha256').update(spki).digest('base64');
}

async function shot(page, name) {
	if (SHOTS) await page.screenshot({ path: path.join(SHOTS, name + '.png'), fullPage: false });
}

// Attente bornée qui ne lève pas : le contrôle qui suit conclut.
// Prédicats toujours en fonction (une chaîne serait évaluée par eval,
// que la CSP de la page refuse).
async function settleOn(page, fn, arg = null, timeout = 5_000) {
	await page.waitForFunction(fn, arg, { timeout }).catch(() => null);
}
const noticeMatches = (source) => new RegExp(source).test((document.getElementById('oryx-demo-f2-notice') || {}).textContent || '');
const NOTICE = () => (document.getElementById('oryx-demo-f2-notice') || {}).textContent || '';

async function openTool(page, tool) {
	await page.click('#menu-btn');
	await page.click(`.tool-item[data-tool="${tool}"]`);
}

async function assistantCount(page) {
	return page.locator('#msgs-decrypter .msg.assistant').count();
}

async function sendDecrypter(page, question) {
	const before = await assistantCount(page);
	await page.fill('#input-decrypter', question);
	await page.click('#send-decrypter');
	await page.waitForFunction((n) => document.querySelectorAll('#msgs-decrypter .msg.assistant').length > n, before, { timeout: 60_000 });
	// ACK : l'outbox se vide une fois la réponse acquittée par F2.
	await page.waitForFunction(() => !localStorage.getItem('oryx_pending_delivery_acks_v1'), null, { timeout: 30_000 });
	return page.locator('#msgs-decrypter .msg.assistant').last().innerText();
}

async function main() {
	const invitations = readJson('invitations.json');
	const alice = invitations.alice;
	const secrets = [alice.token];
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	// Clés que web-v2 crée de lui-même au démarrage d'un navigateur vierge
	// (identifiants locaux historiques, non transmis à F2) : référence pour
	// vérifier qu'aucun état utilisateur ne survit à la déconnexion.
	const fresh = await browser.newContext();
	const freshPage = await fresh.newPage();
	await freshPage.goto(`${ORIGIN}/demo-f2/`);
	await freshPage.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
	const bootKeys = await freshPage.evaluate(() => [...Object.keys(localStorage), ...Object.keys(sessionStorage)]);
	await fresh.close();

	const context = await browser.newContext({ viewport: { width: 420, height: 860 } });
	// Toute violation CSP remonte comme erreur console (contrôlée en fin).
	await context.addInitScript(() => document.addEventListener('securitypolicyviolation',
		(e) => console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI)));
	const page = await context.newPage();
	const requests = [];
	const consoleErrors = [];
	let aborted = 0;  // requêtes coupées volontairement (scénarios sans confirmation F2)
	page.on('request', (r) => requests.push({ url: r.url(), method: r.method() }));
	page.on('response', (r) => { const u = new URL(r.url()); requests.push({ status: r.status(), path: u.pathname, method: r.request().method() }); });
	page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
	page.on('pageerror', (e) => consoleErrors.push(String(e)));
	const refusedLocally = async () => page.evaluate(() => window.__oryxDemoF2.refused.map(r => r.method + ' ' + r.path));

	// 1. Activation (invitation) + liaison e-mail ------------------------------
	await page.goto(`${ORIGIN}/demo-f2/#invitation=${alice.token}`);
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
	check('fragment_invitation_retire_de_l_url', !page.url().includes('#') && !page.url().includes(alice.token));
	await shot(page, '1-connexion');
	await page.click('#oryx-demo-f2-invitation button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="link"]');
	check('activation_invitation', true);
	await page.fill('#oryx-demo-f2-link input[name=email]', alice.email);
	await page.click('#oryx-demo-f2-link button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="link-code"]');
	const linkCode = await waitForCode(alice.email, null);
	const linkSentAt = Date.now();
	secrets.push(linkCode);
	await page.fill('#oryx-demo-f2-link-code input[name=code]', linkCode);
	await page.click('#oryx-demo-f2-link-code button');
	await page.waitForSelector('#oryx-demo-f2-bar.visible');
	check('liaison_email_otp_et_session_prete', await page.evaluate(() => window.__oryxDemoF2.isReady()));

	// 2. Recherche et sélection d'une entreprise fictive -----------------------
	await openTool(page, 'recherche');
	await page.fill('#search-input', 'orexia');
	await page.press('#search-input', 'Enter');
	await page.waitForSelector('#search-result .result-card .oryx-demo-f2-select');
	check('recherche_entreprise_fictive', (await page.innerText('#search-result .ticker')) === 'ORXA.PA'
		&& (await page.innerText('#search-result .name')) === 'Orexia Systemes SA');
	await page.click('#search-result .oryx-demo-f2-select');
	check('selection_vers_decrypter', (await page.inputValue('#ticker-decrypter')) === 'ORXA.PA'
		&& await page.isVisible('.view[data-view="decrypter"]'));

	// 3-4. Décrypter jusqu'à la thèse ------------------------------------------
	const first = await sendDecrypter(page, 'Je voudrais comprendre Orexia Systemes.');
	check('decrypter_premier_echange', first.includes('Réponse IA simulée') && /business/i.test(first));
	let last = first;
	for (const answer of STEP_ANSWERS) last = await sendDecrypter(page, answer);
	check('decrypter_six_echanges_acquittes', (await assistantCount(page)) === 6);
	check('decrypter_synthese_finale', /synth[eè]se/i.test(last));
	await shot(page, '2-decrypter');
	await openTool(page, 'theses');
	await page.waitForSelector('.thesis-card .thesis-badge.done', { timeout: 30_000 });
	const thesisText = await page.locator('.thesis-card .thesis-text').first().textContent();
	check('these_construite_et_consultee', (await page.innerText('.thesis-card h3')) === 'ORXA.PA' && thesisText.trim().length > 20);
	await shot(page, '3-these');

	// 5. Portefeuille ---------------------------------------------------------
	await openTool(page, 'portefeuille');
	await page.fill('#pf-ticker', 'ORXA.PA');
	await page.fill('#pf-quantite', '10');
	await page.fill('#pf-prix-achat', '80.5');
	await page.selectOption('#pf-enveloppe', 'PEA');
	await page.click('#pf-add-btn');
	await page.waitForSelector('.position-card .position-card-ticker:has-text("ORXA.PA")');
	check('portefeuille_position_ajoutee', (await page.locator('.position-card').count()) === 1);
	await shot(page, '4-portefeuille');

	// Portefeuille sans confirmation F2 (requêtes coupées, renvoi compris) :
	// aucune position locale, aucune suppression apparente, message explicite.
	const cut = (method) => async (route) => {
		if (route.request().method() !== method) return route.continue();
		aborted++;
		return route.abort();
	};
	await page.route('**/api/v2/me/portfolio', cut('POST'));
	await page.fill('#pf-ticker', 'VELU.PA');
	await page.fill('#pf-quantite', '5');
	await page.click('#pf-add-btn');
	await settleOn(page, noticeMatches, 'non enregistrée');
	await page.waitForTimeout(500);
	check('portefeuille_ajout_non_confirme_sans_position_locale', (await page.locator('.position-card').count()) === 1
		&& !(await page.locator('.position-card-ticker:has-text("VELU.PA")').count()));
	await page.unroute('**/api/v2/me/portfolio');
	await page.route('**/api/v2/me/portfolio/*', cut('DELETE'));
	await page.click('.position-card-delete');
	await page.waitForTimeout(800);
	check('portefeuille_suppression_non_confirmee_position_conservee', (await page.locator('.position-card').count()) === 1
		&& /non enregistrée/.test(await page.evaluate(NOTICE)));
	await page.unroute('**/api/v2/me/portfolio/*');

	// Niveau (mutation versionnée) --------------------------------------------
	await openTool(page, 'profil');
	await page.click('#level-btn-avance');
	await page.waitForFunction(() => window.__oryxDemoF2.trace.some(t => t.method === 'PUT' && t.path === '/api/v2/me/level' && t.status === 200));
	check('niveau_modifie_par_f2', true);

	// 6. Rechargement et reprise de session ------------------------------------
	await page.reload();
	await page.waitForSelector('#oryx-demo-f2-bar.visible', { timeout: 30_000 });
	check('reprise_session_sans_reconnexion', !(await page.isVisible('#oryx-demo-f2-auth.visible')));
	await openTool(page, 'portefeuille');
	await page.waitForSelector('.position-card .position-card-ticker:has-text("ORXA.PA")');
	check('reprise_portefeuille', (await page.locator('.position-card').count()) === 1);
	await openTool(page, 'theses');
	await page.waitForSelector('.thesis-card .thesis-badge.done');
	check('reprise_these', (await page.locator('.thesis-card').count()) === 1);
	check('reprise_niveau', await page.evaluate(() => localStorage.getItem('oryx_level') === 'avance'));

	// Sécurité vue du navigateur --------------------------------------------
	const cookies = await context.cookies(ORIGIN);
	check('cookies_host_httponly_secure', cookies.length > 0 && cookies.every(c => c.name.startsWith('__Host-') && c.httpOnly
		&& c.secure && c.sameSite === 'Lax' && c.path === '/'), { cookies: cookies.length });
	check('aucun_cookie_lisible_par_script', (await page.evaluate(() => document.cookie)) === '');
	const storage = await page.evaluate(() => ({ local: { ...localStorage }, session: { ...sessionStorage } }));
	const stored = JSON.stringify(storage);
	check('stockage_sans_secret_ni_donnee_financiere', !secrets.some(s => stored.includes(s))
		&& !stored.includes(thesisText.trim().slice(0, 40)) && !stored.includes('Réponse IA')
		&& !('oryx_v2_portfolio' in storage.local) && !stored.includes('80.5'), { local_keys: Object.keys(storage.local).sort(), session_keys: Object.keys(storage.session).sort() });

	// 7. Déconnexion ------------------------------------------------------------
	// Non confirmée par F2 (requête coupée) : jamais présentée comme réussie.
	await page.route('**/api/auth/f2/logout', cut('POST'));
	await page.click('#oryx-demo-f2-logout');
	await settleOn(page, noticeMatches, 'Déconnexion non confirmée');
	await page.waitForTimeout(500);
	await page.unroute('**/api/auth/f2/logout');
	check('deconnexion_non_confirmee_session_conservee', /Déconnexion non confirmée/.test(await page.evaluate(NOTICE))
		&& await page.isVisible('#oryx-demo-f2-bar.visible')
		&& !(await page.isVisible('#oryx-demo-f2-auth.visible'))
		&& await page.evaluate(() => !!localStorage.getItem('oryx_demo_f2_generation_id')));
	await page.reload();
	await settleOn(page, () => document.querySelector('#oryx-demo-f2-bar.visible, #oryx-demo-f2-auth.visible'), null, 30_000);
	await page.waitForTimeout(500);
	check('deconnexion_non_confirmee_session_toujours_active_cote_f2', !(await page.isVisible('#oryx-demo-f2-auth.visible')));
	if (await page.isVisible('#oryx-demo-f2-logout')) await page.click('#oryx-demo-f2-logout');
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]', { timeout: 30_000 });
	check('deconnexion_confirmee_par_f2_annoncee', /Déconnexion confirmée par F2/.test(await page.innerText('.oryx-demo-f2-message')));
	const afterLogout = await page.evaluate(() => ({ ...localStorage, ...sessionStorage }));
	const residual = Object.keys(afterLogout).filter(k => !bootKeys.includes(k));
	const residualText = JSON.stringify(afterLogout);
	check('deconnexion_sans_etat_residuel', residual.length === 0 && !('oryx_demo_f2_generation_id' in afterLogout)
		&& !secrets.some(s => residualText.includes(s)) && afterLogout.oryx_level !== 'avance', { residual_keys: residual });
	check('deconnexion_cookie_session_efface', !(await context.cookies(ORIGIN)).some(c => c.name.startsWith('__Host-oryx-active-')));
	await shot(page, '5-deconnexion');

	// Connexion OTP (intervalle minimal de 60 s entre deux codes respecté) ---
	const wait = ISSUE_MIN_INTERVAL_MS - (Date.now() - linkSentAt);
	if (wait > 0) await new Promise(r => setTimeout(r, wait));
	await page.fill('#oryx-demo-f2-sign-in input[name=email]', alice.email);
	await page.click('#oryx-demo-f2-sign-in button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="sign-in-code"]');
	const signInCode = await waitForCode(alice.email, linkCode);
	secrets.push(signInCode);
	await page.fill('#oryx-demo-f2-sign-in-code input[name=code]', '00000000' === signInCode ? '11111111' : '00000000');
	await page.click('#oryx-demo-f2-sign-in-code button');
	await page.waitForFunction(() => /incorrect/i.test(document.querySelector('.oryx-demo-f2-message').textContent));
	check('connexion_code_incorrect_refuse', await page.isVisible('#oryx-demo-f2-auth.visible'));
	await page.fill('#oryx-demo-f2-sign-in-code input[name=code]', signInCode);
	await page.click('#oryx-demo-f2-sign-in-code button');
	await page.waitForSelector('#oryx-demo-f2-bar.visible');
	await openTool(page, 'portefeuille');
	await page.waitForSelector('.position-card .position-card-ticker:has-text("ORXA.PA")');
	check('connexion_otp_meme_utilisateur', (await page.locator('.position-card').count()) === 1
		&& await page.evaluate(() => localStorage.getItem('oryx_level') === 'avance'));

	// Perte de session (cookie de session retiré) puis autre identité (bruno)
	// dans le même navigateur : aucune donnée d'alice accessible.
	await context.clearCookies({ name: /^__Host-oryx-active-/ });
	await openTool(page, 'theses');
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]', { timeout: 30_000 });
	await page.waitForTimeout(1_000);  // laisse une éventuelle purge et un rechargement se produire
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]', { timeout: 30_000 });
	const lostState = await page.evaluate(() => ({ ...localStorage, ...sessionStorage }));
	check('perte_session_annoncee_et_etat_purge', /Session expirée ou révoquée/.test(await page.innerText('.oryx-demo-f2-message'))
		&& !('oryx_demo_f2_generation_id' in lostState) && lostState.oryx_level !== 'avance'
		&& !Object.keys(lostState).some(k => k === 'oryx_pending_delivery_acks_v1' || k === 'oryx_demo_f2_reservations'),
		{ residual_keys: Object.keys(lostState).filter(k => !bootKeys.includes(k)) });
	const bruno = invitations.bruno;
	secrets.push(bruno.token);
	await page.fill('#oryx-demo-f2-invitation input[name=token]', bruno.token);
	await page.click('#oryx-demo-f2-invitation button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="link"]');
	await page.fill('#oryx-demo-f2-link input[name=email]', bruno.email);
	await page.click('#oryx-demo-f2-link button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="link-code"]');
	const brunoCode = await waitForCode(bruno.email, null);
	secrets.push(brunoCode);
	await page.fill('#oryx-demo-f2-link-code input[name=code]', brunoCode);
	await page.click('#oryx-demo-f2-link-code button');
	await page.waitForSelector('#oryx-demo-f2-bar.visible');
	await openTool(page, 'portefeuille');
	await page.waitForSelector('.portfolio-empty');
	const brunoPortfolio = await page.locator('.position-card').count();
	await openTool(page, 'theses');
	await page.waitForSelector('.theses-empty');
	const brunoView = await page.evaluate(() => ({ messages: document.querySelectorAll('#msgs-decrypter .msg.user, #msgs-decrypter .msg.assistant').length,
		text: document.body.innerText, storage: JSON.stringify({ ...localStorage, ...sessionStorage }), level: localStorage.getItem('oryx_level') }));
	check('autre_identite_sans_donnee_precedente', brunoPortfolio === 0 && brunoView.messages === 0
		&& !brunoView.text.includes('ORXA.PA') && !brunoView.storage.includes(thesisText.trim().slice(0, 40))
		&& brunoView.level !== 'avance');
	await page.click('#oryx-demo-f2-logout');
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');

	// Bilan réseau : aucune route historique, aucune requête externe ---------
	const seen = requests.filter(r => r.url).map(r => new URL(r.url));
	const external = seen.filter(u => u.origin !== ORIGIN).map(u => u.origin);
	const legacy = seen.filter(u => LEGACY.some(re => re.test(u.pathname))).map(u => u.pathname);
	const outside = seen.filter(u => u.origin === ORIGIN && !ALLOWED.some(re => re.test(u.pathname))).map(u => u.pathname);
	check('aucune_requete_externe', external.length === 0, { external });
	check('aucune_route_historique_appelee', legacy.length === 0, { legacy });
	check('requetes_limitees_a_demo_et_f2', outside.length === 0, { outside: [...new Set(outside)] });
	// Seuls refus attendus : identity_link_required juste après chaque
	// activation (contrat F2 : liaison e-mail exigée), le code volontairement
	// faux et la requête portée par la session retirée.
	const failures = requests.filter(r => r.status >= 400).map(r => `${r.method} ${r.path} ${r.status}`);
	const expected = ['GET /api/v2/me 403', 'POST /api/auth/f2/sign-in/verify 401', 'GET /api/v2/me/analysis-overview 401',
		'GET /api/v2/me 403'];
	check('refus_f2_limites_aux_cas_attendus', JSON.stringify(failures) === JSON.stringify(expected), { failures });
	const unexpectedConsole = consoleErrors.filter(m => !/^Failed to load resource: (the server responded with a status of (403|401) |net::ERR_FAILED)/.test(m));
	check('aucune_erreur_js_ni_violation_csp', unexpectedConsole.length === 0
		&& consoleErrors.length - unexpectedConsole.length === expected.length + aborted, { console_errors: unexpectedConsole.slice(0, 5) });
	const summary = { checks: results.length, failed: results.filter(r => !r.ok).map(r => r.check),
		f2_requests: seen.filter(u => /^\/api\//.test(u.pathname)).length, refused_locally: [...new Set(await refusedLocally())] };
	const text = JSON.stringify({ results, summary });
	check('sortie_sans_secret', !secrets.some(s => text.includes(s)));
	console.log(JSON.stringify(summary));
	await browser.close();
	return summary.failed.length === 0 && results.every(r => r.ok) ? 0 : 1;
}

main().then(code => process.exit(code), (err) => { console.error(String(err && err.stack || err).split('\n').slice(0, 4).join('\n')); process.exit(2); });
