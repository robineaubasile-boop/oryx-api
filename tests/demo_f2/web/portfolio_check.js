// Démonstration isolée F2 (J3-F) — Portefeuille et le profil commun, dans
// l'interface web-v2 et dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh portfolio-browser
//
// demo.sh prépare les thèses, puis lance ce programme deux fois, de part et
// d'autre de l'évaluation faite par l'opérateur :
//   avant : Alice, Bruno et Chloé saisissent les MÊMES lignes et demandent le même
//           rapport (cas A) ; Alice et Chloé interrogent Décrypter, Éducation et
//           Coach ; puis Alice répond à la question du rapport, Chloé en recopie une phrase ;
//   apres : nouvelle connexion, EXACTEMENT les mêmes demandes (cas B).
// Réponses et cours SIMULÉS. Même cadre que coach_check.js (certificat épinglé,
// codes OTP jamais affichés).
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
const PORTFOLIO = '/api/v2/me/portfolio-analysis/';
const TICKER = 'VELU.PA';
const HOLDINGS = [['ORXA.PA', '20'], ['VELU.PA', '30'], ['KAMB.AS', '8'], ['MONF.PA', '8']];
// Textes identiques à ceux des modules Python (vérifié par tests/test_demo_f2.py).
const TEXTS = {
	decrypter: "Velunor peut-elle reculer en même temps que mes autres lignes, même dans un autre secteur ?",
	education: "Deux entreprises de secteurs différents peuvent-elles dépendre de la même chose ?",
	coach: "J'envisage d'ajouter une ligne à mon portefeuille. Comment savoir si elle dépend de la même chose que les autres ?",
	task: "Quelles lignes reposent selon toi sur la même hypothèse, et que deviendrait l'ensemble si elle tombait ?",
	weight: "Pose-moi une question sur le poids de mes lignes.",
	weightTask: "Orexia pèse plus de la moitié de l'ensemble. Qu'est-ce que cela change si ta thèse reste la même ?",
	alice: "Orexia et Velunor n'ont pas le même secteur, mais je les ai achetées avec la même attente : que les usines tournent. Si elles ralentissent deux ans, Orexia perd des abonnements et Velunor vend moins d'électricité. Le fonds ne me protège pas vraiment, il détient les deux. Kambrel, elle, vend à des gens qui mangent de toute façon : c'est la ligne qui tiendrait.",
	chloe: "Les lignes qui ne bougent pas comptent autant que les autres.",
};
// [rappel, explication] du générateur simulé : rapport, puis autres surfaces.
const REVENUE = ['Pour les ventes de chaque ligne, pars de ses clients', "Ce qui fait les ventes d'une ligne"];
const COSTS = ['Pour les résultats, garde en tête les coûts fixes', 'Pourquoi un résultat réagit plus que les ventes'];
const COMMON = {
	report: ['compare leurs thèses deux à deux', 'un loueur de parasols et un glacier'],
	decrypter: ['cherche ce que Velunor suppose en commun', 'Ce que des lignes supposent ensemble.'],
	education: ['tu sais déjà le chercher', 'Un fabricant de skis et une station de montagne'],
	coach: ['applique ta méthode', "D'abord, ce que la nouvelle ligne attend."],
};
const recalls = (text, [short, long]) => text.includes(short) && !text.includes(long);
const explains = (text, [short, long]) => text.includes(long) && !text.includes(short);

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
	await page.click(`.nav-item[data-nav="${view}"]`);
	if (view === 'decrypter') await page.fill('#ticker-decrypter', TICKER);
	const messages = page.locator(`#msgs-${view} .msg.assistant, #msgs-${view} .msg.system`);
	const before = await messages.count();
	await page.fill(`#input-${view}`, question);
	await page.click(`#send-${view}`);
	await page.waitForFunction(([v, n]) => document.querySelectorAll(`#msgs-${v} .msg.assistant, #msgs-${v} .msg.system`).length > n,
		[view, before], { timeout: 60_000 });
	return messages.last().innerText();
}

async function openPortfolio(page) {
	await page.click('#menu-btn');
	await page.click('.tool-item[data-tool="portefeuille"]');
	await page.waitForSelector('#pf-ticker');
}

async function shot(page, target, name) {
	if (!SHOTS) return;
	await page.locator(target).first().evaluate((e) => e.scrollIntoView());
	await page.evaluate(() => window.scrollBy(0, -90));  // sous l'en-tête fixe
	await page.screenshot({ path: path.join(SHOTS, name + '.png') });
}

// Un élément en entier : fenêtre assez haute, sans les éléments fixes.
async function whole(page, selector, name) {
	if (!SHOTS) return;
	const size = page.viewportSize();
	const style = await page.addStyleTag({ content: '#menu-btn, .bottom-nav, #oryx-demo-f2-bar { visibility: hidden !important; }' });
	await page.setViewportSize({ width: size.width, height: 2400 });
	await page.locator(selector).screenshot({ path: path.join(SHOTS, name + '.png') });
	await style.evaluate((e) => e.remove());
	await page.setViewportSize(size);
}

async function report(page) {
	await page.click('#pf-analyze-btn');
	await page.waitForSelector('#pf-analysis-zone > .portfolio-analysis', { timeout: 60_000 });
	await page.waitForSelector('#oryx-demo-f2-exchange textarea');
	return page.locator('.portfolio-analysis').innerText();
}

// Faits seuls, sans l'heure du relevé.
const facts = (text) => text.split('[Réponse IA simulée')[0].replace(/Relevé le [^(]+/, '');

async function main() {
	if (!['avant', 'apres'].includes(PHASE)) throw new Error('phase attendue : avant | apres');
	const before = PHASE === 'avant';
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	const errors = [];
	const paths = new Set();
	const questions = [];

	async function journey(label) {
		const context = await browser.newContext({ viewport: { width: 480, height: 860 }, deviceScaleFactor: 2 });
		const page = await context.newPage();
		const calls = [];
		const seen = {};
		page.on('pageerror', (e) => errors.push(String(e)));
		page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
		page.on('request', (r) => {
			const u = new URL(r.url());
			paths.add(u.origin === ORIGIN ? u.pathname : u.origin);
			if (u.pathname.startsWith(PORTFOLIO)) calls.push({ kind: u.pathname.slice(PORTFOLIO.length), body: JSON.parse(r.postData()) });
		});
		const acks = async (n) => {
			for (let i = 0; i < 100 && calls.filter(c => c.kind === 'ack').length < n; i++) await page.waitForTimeout(50);
		};
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		if (label !== 'bruno') {
			for (const view of ['decrypter', 'education', 'coach']) {
				seen[view] = await ask(page, view, TEXTS[view]);
				await shot(page, `#msgs-${view} .msg.user`, `${label}-${view}-${PHASE}`);
			}
		}
		await openPortfolio(page);
		if (before) {
			for (const [i, [ticker, quantity]] of HOLDINGS.entries()) {
				await page.fill('#pf-ticker', ticker);
				await page.fill('#pf-quantite', quantity);
				await page.click('#pf-add-btn');
				await page.waitForFunction(n => document.querySelectorAll('.position-card').length === n, i + 1);
				await page.waitForTimeout(400);  // relecture F2 qui suit chaque mutation
			}
		}
		const total = await page.locator('.portfolio-summary-value').innerText();
		check(`${label}_total_sans_cours_jamais_nul_${PHASE}`, /^indisponible/.test(total), { total });
		seen.report = await report(page);
		questions.push(JSON.stringify([calls[0].body.question, calls[0].body.context]));
		await acks(1);
		await whole(page, '#pf-analysis-zone > .portfolio-analysis', `${label}-rapport-${PHASE}`);
		if (before && label !== 'bruno') {
			check(`${label}_question_sans_marqueur`, seen.report.includes(TEXTS.task) && !seen.report.includes('ORYX_TASK'));
			await page.fill('#oryx-demo-f2-exchange textarea', TEXTS[label]);
			await page.click('#oryx-demo-f2-exchange button');
			await page.waitForSelector('#oryx-demo-f2-exchange .msg.assistant', { timeout: 60_000 });
			await acks(2);
			await whole(page, '#oryx-demo-f2-exchange', `${label}-reponse-au-rapport`);
			// Chaque réponse est confirmée APRÈS son affichage et AVANT le message suivant.
			check(`${label}_ack_apres_chaque_reponse`, calls.map(c => c.kind).join() === 'turns,ack,turns,ack');
			check(`${label}_corps_minimal`, calls.every(c => Object.keys(c.body).sort().join() === (c.kind === 'ack'
				? 'assistant_turn_id,conversation_key' : 'client_turn_id,context,conversation_key,question')));
		}
		if (before && label === 'alice') {  // nouvelle question dans la même conversation : ses faits sont affichés
			await page.fill('#oryx-demo-f2-exchange textarea', TEXTS.weight);
			await page.click('#oryx-demo-f2-exchange button');
			await page.waitForFunction(() => document.querySelectorAll('#oryx-demo-f2-exchange .msg.assistant').length === 2, null, { timeout: 60_000 });
			await acks(3);
			const again = await page.locator('#oryx-demo-f2-exchange .msg.assistant').last().innerText();
			check('alice_nouvelle_question_avec_ses_faits', facts(again).includes('3 141,30 €') && facts(again).includes('20 × 84,20 €')
				&& again.includes(TEXTS.weightTask) && calls.filter(c => c.kind === 'ack').length === 3);
			await whole(page, '#oryx-demo-f2-exchange', 'alice-nouvelle-question');
		}
		return seen;
	}
	const [alice, chloe, bruno] = await Promise.all((before ? ['alice', 'chloe', 'bruno'] : ['alice', 'chloe']).map(journey));
	const all = [alice, chloe, bruno].filter(Boolean);
	check('A_memes_requetes', new Set(questions).size === 1);
	check('A_memes_faits_pour_tous', new Set(all.map(s => facts(s.report))).size === 1
		&& facts(alice.report).includes('3 141,30 €') && facts(alice.report).includes('cours synthétiques'));
	if (before) {
		check('A_alice_ventes_rappelees_couts_expliques', recalls(alice.report, REVENUE) && explains(alice.report, COSTS));
		check('A_bruno_couts_rappeles_ventes_expliquees', recalls(bruno.report, COSTS) && explains(bruno.report, REVENUE));
	}
	for (const view of ['report', 'decrypter', 'education', 'coach']) {
		check(`B_alice_${view}_${PHASE}`, (before ? explains : recalls)(alice[view], COMMON[view]));
		check(`B_chloe_${view}_${PHASE}`, explains(chloe[view], COMMON[view]));
	}
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p)), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ phase: PHASE, checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
