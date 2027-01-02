// Rendu des réponses des modèles dans web-v2 : formats voulus, protection
// contre le HTML, fidélité du texte. Aucun réseau.
const { test } = require('node:test');
const assert = require('node:assert');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const HTML = fs.readFileSync(path.join(__dirname, '..', '..', 'web-v2', 'index.html'), 'utf8');
const MARKDOWN_IT_SHA256 = '9d7e8bd9600950dc16b83a1e1c71de34cf9011eaa5abf0669f190ff71fbe06ed';

const dom = new JSDOM(HTML, {
	url: 'http://localhost/web-v2/', runScripts: 'dangerously', pretendToBeVisual: true,
	beforeParse(window) {
		window.fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
		window.localStorage.setItem('oryx_user_id', 'test-user');
		window.localStorage.setItem('oryx_migrated_v1', 'true');
	},
});
const { window } = dom;
test.after(() => window.close());

function into(html) {
	const div = window.document.createElement('div');
	div.innerHTML = html;
	return div;
}
const chat = (text) => into(window.formatChatMessage(text));
const report = (text) => into(window.formatPortfolioAnalysis(text));
const texts = (root, selector) => [...root.querySelectorAll(selector)].map(n => n.textContent);

const TABLE = '| Poste | Début | Fin |\n|---|---:|---|\n| Stocks | 10 000 € | 14 000 € |\n| **BFR** | 9 000 € | 15 000 € |';

test('la bibliothèque intégrée est la distribution publiée, dans l\'unique script', () => {
	const lib = HTML.split('/* BEGIN markdown-it */\n')[1].split('\n/* END markdown-it */')[0];
	assert.strictEqual(crypto.createHash('sha256').update(lib).digest('hex'), MARKDOWN_IT_SHA256);
	assert.strictEqual(HTML.split('<script').length, 2);
});

test('paragraphes séparés et retours à la ligne conservés', () => {
	const root = chat('L\'IDÉE\n\nligne 1\nligne 2\n\nfin');
	assert.deepStrictEqual(texts(root, 'p'), ['L\'IDÉE', 'ligne 1\nligne 2', 'fin']);
	assert.strictEqual(root.querySelectorAll('br').length, 1);
});

test('titres, gras et italique', () => {
	const root = chat('## Titre\n\nun **mot** et *un autre* et _encore_');
	assert.deepStrictEqual(texts(root, 'h2'), ['Titre']);
	assert.deepStrictEqual(texts(root, 'strong'), ['mot']);
	assert.deepStrictEqual(texts(root, 'em'), ['un autre', 'encore']);
});

test('sous-listes imbriquées, puces « • » comprises', () => {
	const root = chat('- a\n  - b\n  - c\n- d');
	assert.deepStrictEqual(texts(root, 'li li'), ['b', 'c']);
	assert.strictEqual(root.querySelectorAll('.md > ul > li').length, 2);
	assert.deepStrictEqual(texts(chat('• x\n• y'), 'li'), ['x', 'y']);
	assert.deepStrictEqual(texts(chat('1. a\n   - b\n2. c'), 'ol > li > ul > li'), ['b']);
});

test('la numérotation reprend au bon numéro après une interruption', () => {
	for (const text of ['1. un\n\ntexte\n\n2. deux\n3. trois', '1. un\n- x\n2. deux\n3. trois']) {
		const lists = [...chat(text).querySelectorAll('ol')];
		assert.deepStrictEqual(lists.map(l => [l.start, l.children.length]), [[1, 1], [2, 2]]);
	}
});

test('tableau dans un cadre défilant, dans les chats et le rapport', () => {
	for (const root of [chat(TABLE), report('COMPOSITION\n\n' + TABLE)]) {
		assert.strictEqual(root.querySelectorAll('.md-table > table').length, 1);
		assert.strictEqual(root.querySelectorAll('tbody tr').length, 2);
		assert.deepStrictEqual(texts(root, 'td strong'), ['BFR']);
		assert.ok(!root.textContent.includes('|'));
	}
});

test('les signes des calculs ne sont jamais interprétés', () => {
	for (const line of ['40*3*2 = 240', '(1 + r)*(40/M)*(2)', '5 * 3 * 2', '(1 + r) × (40 / M)^(1/N) − 1', 'a_b_c', 'prix < 10 & marge > 5']) {
		const root = chat(line);
		assert.strictEqual(root.textContent.trim(), line);
		assert.strictEqual(root.querySelectorAll('em, strong, li').length, 0, line);
	}
	assert.strictEqual(chat('+ 5 % de croissance').textContent.trim().replace('\u00a0', ' '), '+ 5 % de croissance');
});

test('rapport Portefeuille : sections, gras, listes, séparateur initial', () => {
	const root = report('-----\n**SITUATION**\n\nTotal : **10 €**\n-----\nRÔLES\n- **LVMH** : luxe\n- TTE : énergie\n-----\n- LVMH : 10 %');
	assert.deepStrictEqual(texts(root, 'h3'), ['SITUATION', 'RÔLES']);
	assert.deepStrictEqual(texts(root, 'strong'), ['10 €', 'LVMH']);
	assert.deepStrictEqual(texts(root, 'li'), ['LVMH : luxe', 'TTE : énergie', 'LVMH : 10 %']);
	assert.ok(!/\*\*|---/.test(root.textContent));
});

const HOSTILE = [
	'<script>window.pwned = 1</script>',
	'<img src=x onerror="window.pwned = 1">',
	'<svg onload="window.pwned = 1"><a href="javascript:window.pwned=1">x</a></svg>',
	'<iframe src="https://evil.test"></iframe>',
	'<style>body{display:none}</style>',
	'[clic](javascript:window.pwned=1)',
	'[clic](https://evil.test)',
	'![x](https://evil.test/pixel.png)',
	'<https://evil.test>',
	'[a]: https://evil.test\n\n[a]',
	'&lt;img src=x onerror=alert(1)&gt;',
];

test('HTML, scripts, liens et images des réponses restent du texte inerte', () => {
	const allowed = new Set(['DIV', 'P', 'BR', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'UL', 'OL', 'LI', 'STRONG', 'EM', 'HR',
		'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD']);
	const attributes = new Set(['class', 'start', 'style', 'tabindex', 'role', 'aria-label']);
	for (const payload of HOSTILE) {
		const wrappers = [payload, `**${payload}**`, `- ${payload}`, `## ${payload}`, `| ${payload} |\n|---|\n| ${payload} |`, `SITUATION\n${payload}`];
		for (const text of wrappers) {
			for (const root of [chat(text), report(text)]) {
				window.document.body.appendChild(root);
				for (const node of root.querySelectorAll('*')) {
					assert.ok(allowed.has(node.tagName), `${node.tagName} produit par ${text}`);
					for (const { name, value } of node.attributes) {
						assert.ok(attributes.has(name), `${name} produit par ${text}`);
						if (name === 'style') assert.match(value, /^text-align:(left|right|center)$/);
					}
				}
				root.remove();
			}
		}
		assert.ok(chat(payload).textContent.includes(payload.split('\n')[0]), payload);
	}
	assert.strictEqual(window.pwned, undefined);
});

test('le message de l\'utilisateur reste du texte brut', () => {
	window.addMessage('msgs-education', '**x** <b>y</b>', 'user');
	const node = window.document.querySelector('#msgs-education .msg.user');
	assert.strictEqual(node.textContent, '**x** <b>y</b>');
	assert.strictEqual(node.children.length, 0);
});

test('réponse vide ou très longue', () => {
	assert.strictEqual(chat('').textContent.trim(), '');
	assert.strictEqual(report('').textContent, '');
	const started = Date.now();
	chat('**a '.repeat(20000));
	chat('- '.repeat(5000) + 'x');
	assert.ok(Date.now() - started < 5000);
});
