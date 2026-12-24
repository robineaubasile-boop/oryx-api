// Démonstration isolée F2 (J3-G) — la progression réelle dans Profil, dans
// l'interface web-v2 et dans un VRAI navigateur.
//
//   tests/demo_f2/demo.sh up && tests/demo_f2/demo.sh pedagogy
//   ORYX_DEMO_SHOTS=<répertoire> tests/demo_f2/demo.sh progression-browser
//
// demo.sh lance ce programme deux fois, de part et d'autre de l'évaluation
// faite par l'opérateur (tests/demo_f2/progression.py evaluate) :
//   avant : Alice, Bruno, Chloé et Daphné (nouvelle) ouvrent Profil ; Alice
//           raisonne dans Coach, Chloé y recopie une explication lue dans Décrypter ; Alice change le niveau
//           qu'elle déclare, recharge la page, puis se déconnecte ;
//   apres : nouvelle connexion ; Alice et Chloé rouvrent Profil. Une preuve de
//           Bruno a été retirée sans recalcul : son Profil est refusé.
// Réponses SIMULÉES. Même cadre que coach_check.js (certificat épinglé, codes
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
const PROGRESSION = '/api/v2/me/progression';
const KEPT = 'progression_cards.json';  // cartes affichées « avant » (répertoire d'état)
// Textes identiques à ceux des modules Python (vérifié par tests/test_demo_f2.py).
const TEXTS = {
	velunor: "Velunor a perdu un cinquième de ses clients industriels : qu'est-ce que cela change pour une thèse d'achat ?",
	ask: "Pose-moi une question pour que je construise ma décision.",
	alice: "Je garde, pour l'instant. J'avais acheté parce que l'industrie signe des contrats longs. Si ces clients ont fermé leurs usines, les autres restent liés et mon idée tient. S'ils sont partis chez un concurrent moins cher, elle tombe, même si le cours remonte demain. Je regarderai donc combien de contrats sont reconduits au prochain rapport.",
	chloe: "si l'hypothèse tombe, la raison d'acheter n'existe plus, même si l'entreprise reste solide.",
};
const THESIS = 'Thèse & risques';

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
const observed = (cards) => cards.filter(c => c.status !== 'not_observed');

async function main() {
	if (!['avant', 'apres'].includes(PHASE)) throw new Error('phase attendue : avant | apres');
	const before = PHASE === 'avant';
	const invitations = JSON.parse(fs.readFileSync(path.join(STATE, 'invitations.json'), 'utf8'));
	const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${spkiPin()}`] });
	const errors = [];
	const paths = new Set();
	const methods = new Set();

	async function journey(label) {
		const context = await browser.newContext({ viewport: { width: 480, height: 860 }, deviceScaleFactor: 2 });
		const page = await context.newPage();
		page.on('pageerror', (e) => errors.push(String(e)));
		page.on('console', (m) => { if (m.type() === 'error' && !(label === 'bruno' && !before && /503/.test(m.text()))) errors.push(m.text()); });
		page.on('request', (r) => {
			const u = new URL(r.url());
			paths.add(u.origin === ORIGIN ? u.pathname : u.origin);
			if (u.pathname === PROGRESSION) methods.add(r.method() + u.search + (r.postData() || ''));
		});
		await page.goto(`${ORIGIN}/demo-f2/`);
		await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
		await signIn(page, invitations[label].email);
		const opened = await openProfile(page);
		await shot(page, `${label}-${before ? '1-avant' : '2-apres'}`);
		if (!before) return opened;
		if (TEXTS[label]) {
			if (label === 'chloe') {
				await page.click('.nav-item[data-nav="decrypter"]');
				await page.fill('#ticker-decrypter', 'VELU.PA');
				check('E_la_copie_est_un_extrait_affiche', (await ask(page, 'decrypter', TEXTS.velunor)).includes(TEXTS.chloe));
			}
			await page.click('.nav-item[data-nav="coach"]');
			await ask(page, 'coach', TEXTS.ask);
			await ask(page, 'coach', TEXTS[label]);
			check(`${label}_repondre_ne_change_rien_avant_evaluation`, same((await openProfile(page)).cards, opened.cards));
		}
		if (label === 'alice') {
			const saved = page.waitForResponse(r => r.url().endsWith('/api/v2/me/level'));
			await page.click('#level-btn-avance');
			check('E_niveau_change', (await saved).status() === 200);
			check('E_niveau_sans_effet_sur_la_progression', same((await openProfile(page)).cards, opened.cards)
				&& await page.locator('#level-btn-avance.active, #level-btn-avance.selected').count() === 1);
			await shot(page, 'alice-1b-niveau-avance');
			await page.reload();
			await page.waitForSelector('#oryx-demo-f2-bar.visible');
			check('D_rechargement', same((await openProfile(page)).cards, opened.cards));
			await page.click('#oryx-demo-f2-logout');
			await page.waitForSelector('#oryx-demo-f2-auth.visible[data-mode="login"]');
			check('D_deconnexion_aucune_carte', await page.locator('.oryx-demo-f2-skill').count() === 0);
		}
		return opened;
	}

	const people = before ? ['alice', 'bruno', 'chloe', 'daphne'] : ['alice', 'bruno', 'chloe'];
	const seen = Object.fromEntries(await Promise.all(people.map(async p => [p, await journey(p)])));
	if (before) {
		const { alice, bruno, chloe, daphne } = Object.fromEntries(people.map(p => [p, seen[p].cards]));
		check('A_douze_competences_meme_ordre', people.every(p => seen[p].cards.length === 12
			&& same(seen[p].cards.map(c => c.label), alice.map(c => c.label))));
		check('A_profils_distincts', !same(alice, bruno) && observed(alice).length > 0 && observed(bruno).length > 0,
			{ alice: observed(alice), bruno: observed(bruno) });
		check('A_evalue_sans_acquis_distinct', alice.some(c => c.status === 'without_stage' && c.capabilities.length === 0));
		check('A_meme_travail_meme_profil', same(alice, chloe));
		check('C_nouvelle_utilisatrice', observed(daphne).length === 0);
		check('aucun_score', people.every(p => !/\d|%/.test(seen[p].message)));
		fs.writeFileSync(path.join(STATE, KEPT), JSON.stringify({ alice, chloe }), { mode: 0o600 });
	} else {
		const kept = JSON.parse(fs.readFileSync(path.join(STATE, KEPT), 'utf8'));
		const changed = seen.alice.cards.filter((c, i) => !same(c, kept.alice[i]));
		check('B_alice_progresse_sur_un_seul_sujet', seen.alice.cards.length === 12 && changed.length === 1
			&& changed[0].label === THESIS && changed[0].status === 'stage' && changed[0].capabilities.length > 0, { changed });
		const copied = seen.chloe.cards.filter((c, i) => !same(c, kept.chloe[i]));
		check('E_chloe_a_recopie_aucun_acquis_de_plus', copied.every(c => c.label === THESIS && c.status === 'without_stage'
			&& c.capabilities.length === 0) && seen.chloe.cards.length === 12, { copied });
		check('E_profil_perime_message_sans_carte', seen.bruno.status === 503 && seen.bruno.cards.length === 0
			&& seen.bruno.message.includes('ne peut pas être affichée pour le moment'), { message: seen.bruno.message });
	}
	check('lecture_seule_sans_parametre', same([...methods], ['GET']));
	check('routes_f2_seulement', [...paths].every(p => /^\/(demo-f2|api\/auth\/f2|api\/v2)\//.test(p) || p === '/api/v2/me'), { paths: [...paths].length });
	check('aucune_erreur_navigateur', errors.length === 0, { errors: errors.slice(0, 3) });
	await browser.close();
	const failed = results.filter(ok => !ok).length;
	console.log(JSON.stringify({ phase: PHASE, checks: results.length, failed }));
	return failed ? 1 : 0;
}

main().then((code) => process.exit(code), (error) => { console.error(String(error)); process.exit(1); });
