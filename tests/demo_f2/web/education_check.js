// Démonstration isolée F2 (J3-D2) — la MÊME question Éducation, posée par Alice
// puis Bruno dans l'interface web-v2, dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh education-browser
//
// Même cadre que decrypter_check.js : outil local hors CI, seul le certificat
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
const TURNS = '/api/v2/me/education/turns';
// Même texte que OPERATING (guidance_classifiers.py ; vérifié par tests/test_demo_f2.py).
const QUESTION = "Pourquoi le résultat opérationnel d'une entreprise peut-il diminuer plus rapidement que son chiffre d'affaires ?";
// Début des deux explications du générateur simulé (simulators.EDUCATION_POINTS).
const REVENUE = "Regarde d'abord d'où vient la baisse des ventes.";
const COSTS = 'Regarde ensuite ce que deviennent les coûts.';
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

async function ask(page, view, question) {
	const messages = page.locator(`#msgs-${view} .msg.assistant, #msgs-${view} .msg.system`);
	const before = await messages.count();
	await page.fill(`#input-${view}`, question);
	await page.click(`#send-${view}`);
	await page.waitForFunction(([v, n]) => document.querySelectorAll(`#msgs-${v} .msg.assistant, #msgs-${v} .msg.system`).length > n,
		[view, before], { timeout: 60_000 });
	return messages.last().innerText();
}

async function shot(page, name) {
	if (!SHOTS) return;
	await page.locator('#msgs-education .msg.user').first().evaluate((e) => e.scrollIntoView());
	await page.screenshot({ path: path.join(SHOTS, name + '.png') });
}

const adapted = (label, text) => text.includes(EXPECTED[label][0]) && !text.includes(EXPECTED[label][1])
	&& text.includes('Réponse IA simulée');

async function main() {
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	const errors = [];
	const paths = new Set();
	const turns = [];

	// Un navigateur (contexte) par personne : les attentes OTP se superposent.
	async function journey(label) {
		const context = await browser.newContext({ viewport: { width: 480, height: 760 }, deviceScaleFactor: 2 });
		await context.addInitScript(() => document.addEventListener('securitypolicyviolation',
			(e) => console.error('CSP violation: ' + e.violatedDirective)));
		const page = await context.newPage();
		page.on('pageerror', (e) => errors.push(String(e)));
		page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
		page.on('request', (r) => {
			const u = new URL(r.url());
			paths.add(u.origin === ORIGIN ? u.pathname : u.origin);
			if (u.pathname === TURNS) turns.push(JSON.parse(r.postData()));
		});
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		await page.click('.nav-item[data-nav="education"]');
		const first = await ask(page, 'education', QUESTION);
		check(`${label}_reponse_adaptee`, adapted(label, first));
		await shot(page, `${label}-1-question`);
		// Déconnexion réelle, puis nouvelle connexion par code.
		await page.click('#oryx-demo-f2-logout');
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		check(`${label}_rien_apres_deconnexion`, !(await page.innerText('body')).includes('Réponse IA simulée'));
		await signIn(page, invitations[label].email);
		await page.click('.nav-item[data-nav="education"]');
		const second = await ask(page, 'education', QUESTION);
		check(`${label}_meme_reponse_apres_reconnexion`, second === first);
		await shot(page, `${label}-2-apres-reconnexion`);
		return { page, first };
	}
	const [alice, bruno] = await Promise.all([journey('alice'), journey('bruno')]);
	check('reponses_differentes_meme_question', alice.first !== bruno.first);
	// Même demande envoyée par les deux : ni identité, ni niveau, ni profil.
	// (J3-D3 : seuls les identifiants de conversation et de tour s'y ajoutent.)
	check('requetes_identiques', turns.length === 4 && new Set(turns.map(t => JSON.stringify([t.question, t.context]))).size === 1
		&& turns.every(t => Object.keys(t).sort().join() === 'client_turn_id,context,conversation_key,question'), { requetes: turns.length });

	// Coach partage /web-chat avec Éducation dans web-v2 : depuis J3-E il a ses propres routes.
	await alice.page.evaluate(() => showView('coach'));
	const coach = await ask(alice.page, 'coach', QUESTION);
	check('coach_ne_passe_pas_par_education', coach.includes('Réponse IA simulée') && turns.length === 4
		&& paths.has('/api/v2/me/coach/turns'));

	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p)), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
