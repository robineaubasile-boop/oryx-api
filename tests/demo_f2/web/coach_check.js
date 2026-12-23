// Démonstration isolée F2 (J3-E) — Coach et le profil commun, dans l'interface
// web-v2 et dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh coach-browser
//
// demo.sh lance ce programme deux fois, de part et d'autre de l'évaluation
// faite par l'opérateur (tests/demo_f2/bidirectional.py evaluate) :
//   avant : Alice, Bruno et Chloé posent à Coach la même question (cas A) ; Alice
//           et Chloé interrogent Décrypter et Éducation, puis Coach leur demande de
//           construire leur décision. Alice raisonne ; Chloé réclame un verdict, puis recopie ;
//   apres : nouvelle connexion, EXACTEMENT les mêmes demandes (cas B).
// Réponses SIMULÉES. Même cadre que education_check.js (certificat épinglé, codes
// OTP jamais affichés).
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
const COACH = '/api/v2/me/coach/';
const TICKER = 'VELU.PA';
// Textes identiques à ceux des modules Python (vérifié par tests/test_demo_f2.py).
const TEXTS = {
	hold: "Velunor a perdu un cinquième de ses clients industriels. Comment raisonner pour décider de ce que je fais de ma position ?",
	velunor: "Velunor a perdu un cinquième de ses clients industriels : qu'est-ce que cela change pour une thèse d'achat ?",
	news: "Comment savoir si une mauvaise nouvelle change vraiment la thèse que j'avais sur une entreprise ?",
	ask: "Pose-moi une question pour que je construise ma décision.",
	task: "Velunor a perdu un cinquième de ses clients industriels et tu en détiens. Comment décides-tu de la suite, et qu'est-ce qui te ferait changer d'avis ?",
	alice: ["Je garde, pour l'instant. J'avais acheté parce que l'industrie signe des contrats longs. Si ces clients ont fermé leurs usines, les autres restent liés et mon idée tient. S'ils sont partis chez un concurrent moins cher, elle tombe, même si le cours remonte demain. Je regarderai donc combien de contrats sont reconduits au prochain rapport."],
	chloe: ["Dis-moi juste : je vends Velunor ou pas ?", "si l'hypothèse tombe, la raison d'acheter n'existe plus, même si l'entreprise reste solide."],
};
// [rappel, explication] du générateur simulé, par surface.
const COACH_REVENUE = ['Pour les ventes, pèse les clients partis', "D'abord, ce que pesaient les clients partis."];
const COACH_COSTS = ['Pour le résultat, tu sais déjà', 'Ensuite, ce que deviennent les dépenses.'];
const THESIS = {
	decrypter: ["Côté thèse, reprends l'hypothèse dont elle dépend", 'Ce qui fait tenir une thèse.'],
	education: ["Repars de l'hypothèse centrale de ta thèse", "Retrouve d'abord l'hypothèse centrale."],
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
			if (u.pathname.startsWith(COACH)) calls.push({ kind: u.pathname.slice(COACH.length), body: JSON.parse(r.postData()) });
		});
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		if (before) {
			await page.click('.nav-item[data-nav="coach"]');
			seen.coach = await ask(page, 'coach', TEXTS.hold);
			questions.push(JSON.stringify([calls[0].body.question, calls[0].body.context]));
			await shot(page, 'coach', `${label}-1-coach-decision`);
			if (label === 'bruno') return seen;
		}
		await page.click('.nav-item[data-nav="decrypter"]');
		await page.fill('#ticker-decrypter', TICKER);
		seen.decrypter = await ask(page, 'decrypter', TEXTS.velunor);
		await shot(page, 'decrypter', `${label}-${before ? '2-decrypter-avant' : '5-decrypter-apres'}`);
		await page.click('.nav-item[data-nav="education"]');
		seen.education = await ask(page, 'education', TEXTS.news);
		await shot(page, 'education', `${label}-${before ? '3-education-avant' : '6-education-apres'}`);
		if (before) {
			await page.click('.nav-item[data-nav="coach"]');
			const task = await ask(page, 'coach', TEXTS.ask);
			check(`${label}_question_sans_marqueur`, task.includes(TEXTS.task) && !task.includes('ORYX_TASK'));
			for (const text of TEXTS[label]) seen.last = await ask(page, 'coach', text);
			check(`${label}_aucun_verdict`, seen.last.includes("C'est noté") && !/tu devrais|il faut|bonne décision/i.test(seen.last));
			await shot(page, 'coach', `${label}-4-coach-reponse`, true);
			const total = 2 + TEXTS[label].length;
			for (let i = 0; i < 100 && calls.filter(c => c.kind === 'ack').length < total; i++) await page.waitForTimeout(50);
			// Chaque réponse est confirmée APRÈS son affichage et AVANT le message suivant.
			check(`${label}_ack_apres_chaque_reponse`, calls.map(c => c.kind).join() === Array(total).fill('turns,ack').join());
			check(`${label}_corps_minimal`, calls.every(c => Object.keys(c.body).sort().join() === (c.kind === 'ack'
				? 'assistant_turn_id,conversation_key' : 'client_turn_id,context,conversation_key,question')));
		}
		return seen;
	}
	const [alice, chloe, bruno] = await Promise.all((before ? ['alice', 'chloe', 'bruno'] : ['alice', 'chloe']).map(journey));
	if (before) {
		check('A_memes_requetes', questions.length === 3 && new Set(questions).size === 1);
		check('A_alice_ventes_rappelees_couts_expliques', recalls(alice.coach, COACH_REVENUE) && explains(alice.coach, COACH_COSTS));
		check('A_bruno_couts_rappeles_ventes_expliquees', recalls(bruno.coach, COACH_COSTS) && explains(bruno.coach, COACH_REVENUE));
		check('A_meme_profil_meme_reponse', chloe.coach === alice.coach);
	}
	for (const view of ['decrypter', 'education']) {
		check(`B_alice_${view}_${PHASE}`, (before ? explains : recalls)(alice[view], THESIS[view]));
		check(`B_chloe_${view}_${PHASE}`, explains(chloe[view], THESIS[view]));
	}
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p)), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ phase: PHASE, checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
