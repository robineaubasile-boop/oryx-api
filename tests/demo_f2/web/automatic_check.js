// Démonstration isolée F2 (J4-A) — la progression avance seule, dans l'interface
// web-v2 et dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up-automatic
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh automatic-browser
//
// Alice et Chloé ont le même profil. Chacune demande quelque chose à Décrypter,
// travaille le sujet dans Éducation (Alice raisonne, Chloé recopie Oryx), rouvre
// Profil, puis repose la même demande. Entre-temps, ce programme ne lance rien :
// le processus automatique de la démonstration évalue et infère.
// Réponses SIMULÉES. Même cadre que progression_check.js.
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
const PROGRESSION = '/api/v2/me/progression';
const TOPIC = 'Rentabilité';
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

// Toute la vue Profil : fenêtre assez haute, sans les éléments fixes.
async function shot(page, name, selector = '.view[data-view="profil"]') {
	if (!SHOTS) return;
	const size = page.viewportSize();
	const style = await page.addStyleTag({ content: '#menu-btn, #bottom-nav, #oryx-demo-f2-bar, #oryx-demo-f2-notice { visibility: hidden !important; }' });
	const height = await page.evaluate(() => document.querySelector('.view[data-view="profil"] .placeholder-wrap').scrollHeight);
	await page.setViewportSize({ width: size.width, height: height + 200 });
	await page.locator(selector).screenshot({ path: path.join(SHOTS, name + '.png') });
	await style.evaluate((e) => e.remove());
	await page.setViewportSize(size);
}

async function openProfile(page) {
	await page.click('.nav-item[data-nav="accueil"]');
	const answered = page.waitForResponse(r => new URL(r.url()).pathname === PROGRESSION);
	await page.click('#menu-btn');
	await page.click('.tool-item[data-tool="profil"]');
	const status = (await answered).status();
	await page.waitForFunction(() => !document.querySelector('#oryx-demo-f2-progression').textContent.includes('Lecture de ta progression'));
	return { status, message: await page.locator('#oryx-demo-f2-progression > div').innerText(),
		cards: await page.locator('.oryx-demo-f2-skill').evaluateAll(nodes => nodes.map(n => ({
			label: n.querySelector('h4').textContent, status: n.dataset.status,
			stage: n.querySelector('.oryx-demo-f2-stage').textContent,
			capabilities: [...n.querySelectorAll('li')].map(li => li.textContent) }))) };
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const topic = (cards) => cards.find(c => c.label === TOPIC);
const others = (cards) => cards.filter(c => c.label !== TOPIC);
const explains = (text) => text.includes(EXPLAINED) && !text.includes(RECALLED);

async function main() {
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	const errors = [];
	const paths = new Set();

	async function journey(label) {
		const context = await browser.newContext({ viewport: { width: 480, height: 860 }, deviceScaleFactor: 2 });
		const page = await context.newPage();
		page.on('pageerror', (e) => errors.push(String(e)));
		// 503 : recalcul en cours, relu ci-dessous.
		page.on('console', (m) => { if (m.type() === 'error' && !/503/.test(m.text())) errors.push(m.text()); });
		page.on('request', (r) => { const u = new URL(r.url()); paths.add(u.origin === ORIGIN ? u.pathname : u.origin); });
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		const decrypt = async () => {
			await page.click('.nav-item[data-nav="decrypter"]');
			await page.fill('#ticker-decrypter', 'VELU.PA');
			return ask(page, 'decrypter', TEXTS.velunor);
		};
		const start = await openProfile(page);
		await shot(page, `${label}-1-avant`);
		const first = await decrypt();
		await page.click('.nav-item[data-nav="education"]');
		for (const text of [TEXTS.lesson, TEXTS.reword, TEXTS[label][0], TEXTS.newCase, TEXTS[label][1]]) await ask(page, 'education', text);
		// L'utilisatrice rouvre simplement Profil, jusqu'à ce que son travail y figure.
		const expected = label === 'alice' ? 'stage' : 'without_stage';
		const since = Date.now();
		let end = await openProfile(page);
		while ((end.status !== 200 || topic(end.cards).status !== expected) && Date.now() - since < 30_000) {
			await page.waitForTimeout(500);
			end = await openProfile(page);
		}
		const waited = Date.now() - since;
		await page.waitForTimeout(4000);  // la seconde réponse est traitée elle aussi
		end = await openProfile(page);
		await shot(page, `${label}-2-apres`);
		return { start, first, end, waited, second: await decrypt() };
	}

	const [alice, chloe] = await Promise.all([journey('alice'), journey('chloe')]);
	check('meme_depart', same(alice.start.cards, chloe.start.cards) && topic(alice.start.cards).status === 'not_observed'
		&& alice.first === chloe.first && explains(alice.first));
	check('alice_progresse_sans_operateur', topic(alice.end.cards).status === 'stage' && topic(alice.end.cards).capabilities.length > 0
		&& same(others(alice.end.cards), others(alice.start.cards)), { carte: topic(alice.end.cards), attente_ms: alice.waited });
	check('chloe_recopie_sans_acquis', topic(chloe.end.cards).status === 'without_stage' && topic(chloe.end.cards).capabilities.length === 0
		&& same(others(chloe.end.cards), others(chloe.start.cards)), { carte: topic(chloe.end.cards), attente_ms: chloe.waited });
	check('decrypter_utilise_le_nouveau_profil_dalice', alice.second.includes(RECALLED) && !alice.second.includes(EXPLAINED));
	check('decrypter_explique_encore_a_chloe', explains(chloe.second));
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p) || p === '/api/v2/me'), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
