// Démonstration isolée F2 (J3-D3) — apprendre dans Éducation, en bénéficier dans
// Décrypter : Alice et Chloé dans l'interface web-v2, dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh bidirectional-browser
//
// demo.sh lance ce programme deux fois, de part et d'autre de l'évaluation
// faite par l'opérateur (tests/demo_f2/bidirectional.py evaluate) :
//   avant : demande Décrypter, puis leçon et deux exercices dans Éducation ;
//   apres : nouvelle connexion, puis EXACTEMENT la même demande Décrypter.
// Même départ, mêmes messages d'Oryx ; Alice raisonne, Chloé recopie. Réponses
// SIMULÉES. Même cadre que education_check.js (certificat épinglé, codes OTP
// jamais affichés).
//
// Sortie : une ligne JSON par contrôle ; code 0 si tous passent.
'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const PHASE = process.argv[2];
const STATE = process.env.ORYX_DEMO_STATE;
const ORIGIN = `https://localhost:${process.env.ORYX_DEMO_PORT || '8443'}`;
const SHOTS = process.env.ORYX_DEMO_SHOTS || null;
const ISSUE_MIN_INTERVAL_MS = 61_000;
const EDUCATION = '/api/v2/me/education/';
const TICKER = 'VELU.PA';
// Textes identiques à ceux des modules Python (vérifié par tests/test_demo_f2.py).
const TEXTS = {
	velunor: 'Si Velunor perdait un cinquième de ses clients industriels, que deviendraient ses ventes et sa marge ?',
	lesson: "Pourquoi le résultat opérationnel d'une entreprise peut-il diminuer plus rapidement que son chiffre d'affaires ?",
	reword: "Donne-moi un exercice pour vérifier si je sais l'expliquer moi-même.",
	newCase: 'Donne-moi un exercice sur un cas nouveau.',
	alice: [
		"Quand les ventes baissent, le loyer et les salaires, eux, tombent toujours. Il y a moins de ventes pour les payer, donc le bénéfice fond plus vite que les ventes.",
		"La salle paie le même loyer, les mêmes machines et les mêmes coachs avec un quart d'abonnés en moins. Si elle encaissait 100 et dépensait 80, dont 10 d'entretien lié aux passages, elle encaisse 75 et dépense 77,5 : le gain de 20 devient une perte de 2,5. Avec un prix baissé d'un quart, elle encaisse aussi 75, mais tout le monde vient encore et l'entretien ne baisse pas : elle perd 5. Sa marge dépend donc de ce qui fait reculer les ventes, pas seulement de leur recul."],
	chloe: [
		"Les coûts variables suivent l'activité (matières, livraisons) ; les coûts fixes restent (loyers, équipes, machines).",
		"Si l'activité baisse de 10 % : 90 − 27 − 60 = 3. Les ventes ont perdu 10 %, le résultat 70 %."],
};
// Réponses Décrypter du générateur simulé (simulators.POINTS) : coûts expliqués ou rappelés.
const EXPLAINED = 'Pourquoi la marge réagit davantage.';
const RECALLED = 'Côté marge, les coûts fixes restent quand les ventes reculent';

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

async function shot(page, view, name, last = false) {
	if (!SHOTS) return;
	const users = page.locator(`#msgs-${view} .msg.user`);
	await (last ? users.last() : users.first()).evaluate((e) => e.scrollIntoView());
	await page.screenshot({ path: path.join(SHOTS, name + '.png') });
}

async function decrypt(page) {
	await page.click('.nav-item[data-nav="decrypter"]');
	await page.fill('#ticker-decrypter', TICKER);
	return ask(page, 'decrypter', TEXTS.velunor);
}

async function main() {
	if (!['avant', 'apres'].includes(PHASE)) throw new Error('phase attendue : avant | apres');
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	const errors = [];
	const paths = new Set();

	async function journey(label) {
		const context = await browser.newContext({ viewport: { width: 480, height: 860 }, deviceScaleFactor: 2 });
		const page = await context.newPage();
		const calls = [];
		page.on('pageerror', (e) => errors.push(String(e)));
		page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
		page.on('request', (r) => {
			const u = new URL(r.url());
			paths.add(u.origin === ORIGIN ? u.pathname : u.origin);
			if (u.pathname.startsWith(EDUCATION)) calls.push({ kind: u.pathname.slice(EDUCATION.length), body: JSON.parse(r.postData()) });
		});
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		const reply = await decrypt(page);
		await shot(page, 'decrypter', `${label}-${PHASE === 'avant' ? '1-decrypter-avant' : '3-decrypter-apres'}`);
		if (PHASE === 'avant') {
			await page.click('.nav-item[data-nav="education"]');
			await ask(page, 'education', TEXTS.lesson);
			for (const [i, request] of [TEXTS.reword, TEXTS.newCase].entries()) {
				const task = await ask(page, 'education', request);
				check(`${label}_exercice_${i + 1}_sans_marqueur`, task.includes('Voici un exercice.') && !task.includes('ORYX_TASK'));
				await ask(page, 'education', TEXTS[label][i]);
			}
			await shot(page, 'education', `${label}-2-education-exercice`, true);
			for (let i = 0; i < 100 && calls.filter(c => c.kind === 'ack').length < 5; i++) await page.waitForTimeout(50);
			// Chaque réponse est confirmée APRÈS son affichage et AVANT le message suivant.
			check(`${label}_ack_apres_chaque_reponse`, calls.map(c => c.kind).join() === Array(5).fill('turns,ack').join());
			check(`${label}_corps_minimal`, calls.every(c => Object.keys(c.body).sort().join() === (c.kind === 'ack'
				? 'assistant_turn_id,conversation_key' : 'client_turn_id,context,conversation_key,question')));
		}
		return reply;
	}
	const [alice, chloe] = await Promise.all([journey('alice'), journey('chloe')]);
	const explains = (text) => text.includes(EXPLAINED) && !text.includes(RECALLED);
	if (PHASE === 'avant') {
		check('avant_meme_reponse', alice === chloe && explains(alice));
	} else {
		check('alice_beneficie_de_son_apprentissage', alice.includes(RECALLED) && !alice.includes(EXPLAINED));
		check('chloe_qui_recopie_garde_lexplication', explains(chloe));
	}
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p)), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ phase: PHASE, checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
