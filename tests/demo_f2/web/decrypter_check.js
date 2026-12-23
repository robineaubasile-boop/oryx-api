// Démonstration isolée F2 (J3-D1) — la MÊME demande Décrypter, posée par Alice
// puis Bruno dans l'interface web-v2, dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh decrypter-browser
//
// Même cadre que browser_check.js : outil local hors CI, seul le certificat
// de la démonstration est accepté (empreinte SPKI), codes OTP lus dans la
// boîte d'envoi simulée et jamais affichés. Réponses SIMULÉES.
//
// Sortie : une ligne JSON par contrôle ; code 0 si tous passent.
'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const STATE = process.env.ORYX_DEMO_STATE;
const ORIGIN = `https://localhost:${process.env.ORYX_DEMO_PORT || '8443'}`;
const SHOTS = process.env.ORYX_DEMO_SHOTS || null;
const ISSUE_MIN_INTERVAL_MS = 61_000;
const TICKER = 'VELU.PA';
// Mêmes textes que VELUNOR et VELUNOR_NEXT (guidance_classifiers.py ;
// vérifié par tests/test_demo_f2.py).
const QUESTION = 'Si Velunor perdait un cinquième de ses clients industriels, que deviendraient ses ventes et sa marge ?';
const FOLLOW_UP = "Et si Velunor en perdait la moitié, qu'est-ce qui changerait pour ses ventes et sa marge ?";
// Début des deux explications du générateur simulé (simulators.POINTS).
const REVENUE = "D'où viennent les ventes.";
const COSTS = 'Pourquoi la marge réagit davantage.';
const EXPECTED = { alice: [COSTS, REVENUE], bruno: [REVENUE, COSTS] };  // [expliqué, non expliqué]

const results = [];
function check(name, ok, detail = {}) {
	results.push(!!ok);
	console.log(JSON.stringify({ check: name, ok: !!ok, ...detail }));
}

function codes(email) {
	return fs.readFileSync(path.join(STATE, 'outbox.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l))
		.filter(l => l.to === email);
}

function spkiPin() {
	const pem = fs.readFileSync(path.join(STATE, 'tls-cert.pem'), 'utf8');
	const spki = new crypto.X509Certificate(pem).publicKey.export({ type: 'spki', format: 'der' });
	return crypto.createHash('sha256').update(spki).digest('base64');
}

async function signIn(page, email) {
	const known = codes(email);
	const last = known.length ? known[known.length - 1].sent_at * 1000 : 0;
	await page.waitForTimeout(Math.max(0, last + ISSUE_MIN_INTERVAL_MS - Date.now()));
	await page.fill('#oryx-demo-f2-sign-in input[name=email]', email);
	await page.click('#oryx-demo-f2-sign-in button');
	await page.waitForSelector('#oryx-demo-f2-auth[data-mode="sign-in-code"]');
	const received = codes(email);
	if (received.length !== known.length + 1) throw new Error('aucun code reçu');
	await page.fill('#oryx-demo-f2-sign-in-code input[name=code]', received[received.length - 1].code);
	await page.click('#oryx-demo-f2-sign-in-code button');
	await page.waitForSelector('#oryx-demo-f2-bar.visible');
}

async function ask(page, question) {
	const messages = page.locator('#msgs-decrypter .msg.assistant');
	const before = await messages.count();
	await page.fill('#ticker-decrypter', TICKER);
	await page.fill('#input-decrypter', question);
	await page.click('#send-decrypter');
	await page.waitForFunction((n) => document.querySelectorAll('#msgs-decrypter .msg.assistant').length > n, before, { timeout: 60_000 });
	await page.waitForFunction(() => !localStorage.getItem('oryx_pending_delivery_acks_v1'), null, { timeout: 30_000 });
	return messages.last().innerText();
}

async function openDecrypter(page) {
	await page.click('.nav-item[data-nav="decrypter"]');
}

async function shot(page, name) {
	if (SHOTS) await page.screenshot({ path: path.join(SHOTS, name + '.png') });
}

const adapted = (label, text) => text.includes(EXPECTED[label][0]) && !text.includes(EXPECTED[label][1])
	&& text.includes('Réponse IA simulée');
const figures = (text) => (text.match(/Données fournies.*/) || [''])[0];

async function main() {
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	// Un seul navigateur : Alice se déconnecte, puis Bruno se connecte.
	const context = await browser.newContext({ viewport: { width: 480, height: 760 }, deviceScaleFactor: 2 });
	await context.addInitScript(() => document.addEventListener('securitypolicyviolation',
		(e) => console.error('CSP violation: ' + e.violatedDirective)));
	const page = await context.newPage();
	const errors = [];
	const paths = new Set();
	page.on('pageerror', (e) => errors.push(String(e)));
	page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
	page.on('request', (r) => { const u = new URL(r.url()); paths.add(u.origin === ORIGIN ? u.pathname : u.origin); });
	await page.goto(`${ORIGIN}/demo-f2/`);
	await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');

	const replies = {};
	for (const label of ['alice', 'bruno']) {
		await signIn(page, invitations[label].email);
		await openDecrypter(page);
		replies[label] = await ask(page, QUESTION);
		check(`${label}_reponse_adaptee`, adapted(label, replies[label]));
		await page.locator('#msgs-decrypter .msg.user').last().evaluate((e) => e.scrollIntoView());
		await shot(page, `${label}-1-demande`);
		// Reprise : page rechargée, session F2 reprise par son cookie.
		await page.reload();
		await page.waitForSelector('#oryx-demo-f2-bar.visible');
		await openDecrypter(page);
		const next = await ask(page, FOLLOW_UP);
		check(`${label}_continuite_apres_reprise`, adapted(label, next));
		await page.locator('#msgs-decrypter .msg.user').last().evaluate((e) => e.scrollIntoView());
		await shot(page, `${label}-2-apres-reprise`);
		await page.click('#oryx-demo-f2-logout');
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		check(`${label}_rien_apres_deconnexion`, !(await page.innerText('body')).includes('Réponse IA simulée'));
	}
	check('reponses_differentes_memes_donnees', replies.alice !== replies.bruno && figures(replies.alice) !== ''
		&& figures(replies.alice) === figures(replies.bruno), { donnees: figures(replies.alice) });
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p)), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
