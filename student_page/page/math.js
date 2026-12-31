// Turns a formula that the tutor wrote in TeX into MathML, which the browser draws and a
// screen reader can read by itself.
//
// It knows what school lessons use. A formula with anything else in it is not shown half
// right: `formula` gives null, and the page shows what the tutor wrote.

const MATHML = 'http://www.w3.org/1998/Math/MathML';

/** @param {string} name @param {...(Node | string)} children */
const m = (name, ...children) => {
  const node = document.createElementNS(MATHML, name);
  node.append(...children);
  return node;
};

/** @param {Element} node @param {Record<string, string>} attributes */
const having = (node, attributes) => {
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
};

/** @param {string} written Pairs of a command and its sign. */
const signs = (written) => {
  const words = written.trim().split(/\s+/);
  return new Map(words.flatMap((word, at) => (at % 2 ? [] : [[word, words[at + 1]]])));
};

const LETTERS = signs(`
  alpha α beta β gamma γ delta δ epsilon ϵ varepsilon ε zeta ζ eta η theta θ vartheta ϑ
  iota ι kappa κ lambda λ mu μ nu ν xi ξ pi π rho ρ sigma σ tau τ upsilon υ phi ϕ
  varphi φ chi χ psi ψ omega ω Gamma Γ Delta Δ Theta Θ Lambda Λ Xi Ξ Pi Π Sigma Σ Phi Φ
  Psi Ψ Omega Ω infty ∞ emptyset ∅ varnothing ∅ ell ℓ hbar ℏ degree ° angle ∠ triangle △
`);

const OPERATORS = signs(`
  times × cdot ⋅ div ÷ pm ± mp ∓ ast ∗ star ⋆ bullet ∙ oplus ⊕ le ≤ leq ≤ leqslant ≤ ge ≥
  geq ≥ geqslant ≥ lt < gt > ll ≪ gg ≫ ne ≠ neq ≠ approx ≈ equiv ≡ sim ∼ simeq ≃ cong ≅
  propto ∝ to → rightarrow → longrightarrow ⟶ leftarrow ← leftrightarrow ↔ Rightarrow ⇒
  implies ⟹ Leftrightarrow ⇔ iff ⟺ rightleftharpoons ⇌ uparrow ↑ downarrow ↓ in ∈ notin ∉
  subset ⊂ subseteq ⊆ supset ⊃ supseteq ⊇ cup ∪ cap ∩ setminus ∖ perp ⊥ parallel ∥ mid ∣
  ldots … dots … cdots ⋯ vdots ⋮ ddots ⋱ therefore ∴ because ∵ forall ∀ exists ∃ neg ¬
  land ∧ lor ∨ partial ∂ nabla ∇ prime ′ circ ∘ langle ⟨ rangle ⟩ lfloor ⌊ rfloor ⌋
  lceil ⌈ rceil ⌉ lvert | rvert | vert | backslash \\ colon :
`);

/** Signs whose limits stand below and above them. */
const WITH_LIMITS = signs('sum ∑ prod ∏');
const INTEGRALS = signs('int ∫ iint ∬ oint ∮');
const FUNCTIONS = new Set(
  ('sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh log ln exp det dim gcd deg ' +
    'arg').split(' '),
);
const LIMITS = new Set(['lim', 'max', 'min', 'sup', 'inf']);
const SPACES = signs(', 0.17em : 0.22em > 0.22em ; 0.28em ! 0em quad 1em qquad 2em enspace 0.5em');
const SETS = signs('N ℕ Z ℤ Q ℚ R ℝ C ℂ P ℙ');
const OVER = signs(`
  hat ^ widehat ^ vec → overrightarrow → overleftrightarrow ↔ dot ˙ ddot ¨
  tilde ~ widetilde ~ overbrace ⏞
`);
const LINES = new Map([
  ['bar', 'overline'],
  ['overline', 'overline'],
  ['underline', 'underline'],
]);
const FRACTIONS = new Set(['frac', 'dfrac', 'tfrac', 'cfrac']);
const AS_TEXT = new Set(
  'text textrm textbf textit textsf mbox mathrm mathsf operatorname'.split(' '),
);
const SAME_LETTERS = new Set(['mathbf', 'mathit', 'boldsymbol', 'mathnormal']);
const WITHOUT_EFFECT = new Set([
  'displaystyle', 'textstyle', 'limits', 'nolimits', 'big', 'Big', 'bigg', 'Bigg', 'bigl',
  'bigr', 'Bigl', 'Bigr', 'biggl', 'biggr', 'Biggl', 'Biggr',
]);
/** What stands around the cells of a table. */
const TABLES = new Map([
  ['matrix', ['', '']],
  ['pmatrix', ['(', ')']],
  ['bmatrix', ['[', ']']],
  ['vmatrix', ['|', '|']],
  ['cases', ['{', '']],
  ['aligned', ['', '']],
  ['align', ['', '']],
  ['align*', ['', '']],
  ['gathered', ['', '']],
]);

const FENCES = '()[]|⟨⟩⌊⌋⌈⌉{}';
/** After these a minus sign belongs to the number: -5, 3 × -2, (-1). */
const OPENS = '([|⟨⌊⌈{,;:';

const TOKENS =
  /\\[A-Za-z]+|\\[^]|\d+(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+\.(?=\s*\\(?:overline|bar)\b)|\d*\.\d+|\d+|\s+|[^]/gu;

class Unknown extends Error {}

class Parser {
  /** @param {string} tex */
  constructor(tex) {
    this.tokens = tex.match(TOKENS) || [];
    this.at = 0;
  }

  peek() {
    while (/^\s/.test(this.tokens[this.at] || '')) this.at += 1;
    return this.tokens[this.at];
  }

  take() {
    const token = this.peek();
    if (token === undefined) throw new Unknown('it ends too early');
    this.at += 1;
    return token;
  }

  /** @param {string} token */
  expect(token) {
    if (this.take() !== token) throw new Unknown(`no ${token}`);
  }

  /** What stands in braces, letter by letter. */
  words() {
    this.expect('{');
    let text = '';
    for (let depth = 1; ; this.at += 1) {
      const token = this.tokens[this.at];
      if (token === undefined) throw new Unknown('a brace stays open');
      if (token === '{') depth += 1;
      if (token === '}') depth -= 1;
      if (!depth) break;
      if (token === '{' || token === '}') continue;
      if (/^\\[A-Za-z]/.test(token) || token === '$') throw new Unknown('a formula in a text');
      text += token.replace(/^\\/, '');
    }
    this.at += 1;
    return text;
  }

  /** @param {(token: string | undefined) => boolean} isEnd The end itself is left. */
  row(isEnd) {
    /** @type {Element[]} */
    const parts = [];
    while (!isEnd(this.peek())) {
      const part = this.withScripts(parts.at(-1));
      if (part) parts.push(...part);
    }
    return parts.length === 1 ? parts[0] : m('mrow', ...parts);
  }

  /** The part that a command is about: a group in braces, or the next sign. */
  argument() {
    if (this.peek() === '{') return this.group();
    const token = this.tokens[this.at];
    // \frac12 is one half.
    if (/^\d\d+$/.test(token || '')) {
      this.tokens.splice(this.at, 1, ...token);
    }
    const part = this.atom(undefined);
    if (!part) throw new Unknown('nothing to work on');
    return part;
  }

  group() {
    this.expect('{');
    const inside = this.row((token) => token === '}' || token === undefined);
    this.expect('}');
    return inside;
  }

  /** @param {Element | undefined} before @returns {Element[] | null} */
  withScripts(before) {
    const base = this.atom(before);
    if (!base) return null;
    /** @type {Element | null} */
    let below = null;
    /** @type {Element | null} */
    let above = null;
    let primes = '';
    for (;;) {
      const token = this.peek();
      if (token === "'" || token === '’') {
        this.at += 1;
        primes += '′';
      } else if (token === '^' && !above) {
        this.at += 1;
        above = this.script();
      } else if (token === '_' && !below) {
        this.at += 1;
        below = this.script();
      } else break;
    }
    /** @type {Element[]} */
    const parts = [];
    // The sign for prime stands high by itself.
    if (primes) parts.push(having(m('mo', primes), { lspace: '0', rspace: '0' }));
    // A ring above is the sign for degrees.
    if (above?.textContent === '∘') {
      above = null;
      parts.push(having(m('mo', '°'), { lspace: '0', rspace: '0' }));
    }
    const limits = base.hasAttribute('movablelimits');
    let all = base;
    if (below && above) all = m(limits ? 'munderover' : 'msubsup', base, below, above);
    else if (below) all = m(limits ? 'munder' : 'msub', base, below);
    else if (above) all = m(limits ? 'mover' : 'msup', base, above);
    parts.unshift(all);
    if (FUNCTIONS.has(base.textContent || '') && base.localName === 'mi') {
      parts.push(m('mo', '\u2061'));
      const next = this.peek();
      if (next !== undefined && !/^(?:[({[)\]}|,.=&+-]|\\left|\\right|\\\\)$/.test(next)) {
        parts.push(having(m('mspace'), { width: '0.17em' }));
      }
    }
    return parts;
  }

  script() {
    const token = this.peek();
    // 10^12 without braces is meant as a whole, whatever TeX makes of it.
    if (/^\d+$/.test(token || '')) return m('mn', this.take());
    // So is 10^-3.
    if (token === '-') {
      this.at += 1;
      return m('mrow', sign('−', undefined), this.argument());
    }
    return this.argument();
  }

  /** @param {Element | undefined} before @returns {Element | null} */
  atom(before) {
    const token = this.take();
    if (token === '{') {
      this.at -= 1;
      return this.group();
    }
    if (/^\.?\d/.test(token)) return m('mn', token);
    if (token.length > 1 && token.startsWith('\\')) return this.command(token.slice(1), before);
    if (/^\p{L}$/u.test(token)) return m('mi', token);
    if (token === '~') return having(m('mspace'), { width: '0.28em' });
    if (/^[}^_&#$\\]$/.test(token)) throw new Unknown(token);
    return sign(token === '-' ? '−' : token, before);
  }

  /** @param {string} name @param {Element | undefined} before @returns {Element | null} */
  command(name, before) {
    if (LETTERS.has(name)) return m('mi', LETTERS.get(name));
    if (OPERATORS.has(name)) return sign(OPERATORS.get(name), before);
    if (FUNCTIONS.has(name)) return m('mi', name);
    if (WITHOUT_EFFECT.has(name)) return null;
    if (name === ' ') return having(m('mspace'), { width: '0.28em' });
    if (SPACES.has(name)) return having(m('mspace'), { width: SPACES.get(name) });
    if ('{}%$#&_|'.includes(name)) return sign(name === '|' ? '∥' : name, before);
    if (AS_TEXT.has(name)) {
      return m('mtext', this.words().replace(/^\s+|\s+$/g, '\u00a0'));
    }
    if (SAME_LETTERS.has(name)) return this.argument();
    if (WITH_LIMITS.has(name)) {
      return having(m('mo', WITH_LIMITS.get(name)), { movablelimits: 'true' });
    }
    if (INTEGRALS.has(name)) return m('mo', INTEGRALS.get(name));
    if (LIMITS.has(name)) return having(m('mo', name), { movablelimits: 'true' });
    if (FRACTIONS.has(name)) return m('mfrac', this.argument(), this.argument());
    if (name === 'binom') {
      const pair = having(m('mfrac', this.argument(), this.argument()), { linethickness: '0' });
      return m('mrow', m('mo', '('), pair, m('mo', ')'));
    }
    if (name === 'sqrt') {
      if (this.peek() !== '[') return m('msqrt', this.argument());
      this.at += 1;
      const degree = this.row((token) => token === ']' || token === undefined);
      this.expect(']');
      return m('mroot', this.argument(), degree);
    }
    if (name === 'mathbb') {
      const set = SETS.get(this.words());
      if (set) return m('mi', set);
    }
    if (OVER.has(name)) {
      return having(m('mover', this.argument(), m('mo', OVER.get(name))), { accent: 'true' });
    }
    if (LINES.has(name)) return having(m('mrow', this.argument()), { class: LINES.get(name) });
    if (name === 'boxed') return having(m('mrow', this.argument()), { class: 'boxed' });
    if (name === 'left') {
      const open = this.fence();
      const inside = this.row((token) => token === '\\right' || token === undefined);
      this.expect('\\right');
      return m('mrow', ...open, inside, ...this.fence());
    }
    if (name === 'begin') return this.table();
    throw new Unknown(name);
  }

  /** What follows \left or \right. It grows with what is between. */
  fence() {
    const token = this.take();
    if (token === '.') return [];
    const name = token.replace(/^\\/, '');
    const written = (token.startsWith('\\') && OPERATORS.get(name)) || name;
    if (!FENCES.includes(written)) throw new Unknown(token);
    return [having(m('mo', written), { fence: 'true', stretchy: 'true' })];
  }

  table() {
    const name = this.words();
    const around = TABLES.get(name);
    if (!around) throw new Unknown(name);
    const table = having(m('mtable'), { class: name.replace('*', '') });
    const isEnd = (/** @type {string | undefined} */ token) =>
      token === '&' || token === '\\\\' || token === '\\end' || token === undefined;
    let row = m('mtr');
    for (;;) {
      row.append(m('mtd', this.row(isEnd)));
      const token = this.take();
      if (token === '&') continue;
      if (row.textContent || token !== '\\end') table.append(row);
      if (token === '\\end') break;
      row = m('mtr');
    }
    if (this.words() !== name) throw new Unknown('another end');
    const [open, close] = around.map((fence) =>
      fence ? [having(m('mo', fence), { fence: 'true', stretchy: 'true' })] : [],
    );
    return m('mrow', ...open, table, ...close);
  }
}

/** @param {string} written @param {Element | undefined} before */
function sign(written, before) {
  const node = m('mo', written);
  if (FENCES.includes(written)) node.setAttribute('stretchy', 'false');
  if ('+−±∓'.includes(written)) {
    const last = before?.textContent || '';
    const isFirst =
      !before || (before.localName === 'mo' && (OPENS.includes(last) || !/[)\]}|!%°′⟩⌋⌉]/.test(last)));
    node.setAttribute('form', isFirst ? 'prefix' : 'infix');
  }
  if (written === '%' || written === '|') having(node, { lspace: '0', rspace: '0' });
  return node;
}

/**
 * @param {string} tex
 * @param {{ block?: boolean }} [how]
 * @returns {Element | null} null when the page should show what was written.
 */
export function formula(tex, { block = false } = {}) {
  try {
    const parser = new Parser(tex);
    const inside = parser.row((token) => token === undefined);
    if (!inside.textContent) return null;
    // Also inside a sentence a fraction is drawn large enough for a child to read.
    return having(m('math', inside), block ? { display: 'block' } : { displaystyle: 'true' });
  } catch (problem) {
    if (problem instanceof Unknown) return null;
    throw problem;
  }
}

// -- the same formula in words ----------------------------------------------------------

const SAID = new Map(
  Object.entries({
    '+': 'plus', '−': 'minus', '±': 'plus or minus', '∓': 'minus or plus', '×': 'times',
    '⋅': 'times', '∗': 'times', '*': 'times', '÷': 'divided by', '/': 'divided by',
    '=': 'equals', '<': 'is less than', '>': 'is greater than',
    '≤': 'is less than or equal to', '≥': 'is greater than or equal to',
    '≠': 'is not equal to', '≈': 'is about', '≅': 'is congruent to', '∼': 'is similar to',
    '≡': 'is equivalent to', '∝': 'is proportional to', '→': 'goes to', '⟶': 'goes to',
    '⇒': 'so', '⟹': 'so', '⇔': 'if and only if', '⟺': 'if and only if',
    '⇌': 'goes to and comes from', '∈': 'is in', '∉': 'is not in', '∪': 'union',
    '∩': 'intersected with', '⊥': 'is perpendicular to', '∥': 'is parallel to',
    '°': 'degrees', '%': 'percent', '!': 'factorial', '′': 'prime', '″': 'double prime',
    '(': 'open parenthesis', ')': 'close parenthesis', '|': 'bar', '[': 'open bracket', ']': 'close bracket', '{': 'either', '∑': 'the sum',
    '∏': 'the product', '∫': 'the integral', '…': 'and so on', '⋯': 'and so on',
    '∴': 'therefore', '∵': 'because', '∠': 'angle', '△': 'triangle', '∞': 'infinity',
    '∅': 'the empty set', '\u2061': '', lim: 'the limit', max: 'the maximum',
    min: 'the minimum', sin: 'sine', cos: 'cosine', tan: 'tangent', cot: 'cotangent',
    sec: 'secant', csc: 'cosecant', ln: 'natural log',
  }),
);
for (const [name, letter] of LETTERS) {
  if (/^[A-Za-z]+$/.test(name) && !SAID.has(letter)) {
    SAID.set(letter, `${/^[A-Z]/.test(name) ? 'capital ' : ''}${name.replace(/^var/, '').toLowerCase()}`);
  }
}

/** @param {Element} node */
const isShort = (node) =>
  /^m[in]$|^mtext$/.test(node.localName) ||
  (node.localName === 'mrow' &&
    node.children.length === 2 &&
    node.children[0].textContent === '−' &&
    isShort(node.children[1]));

/** Names of fractions that children learn. */
const PARTS = ['', '', 'half', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth'];

/** @param {Element} above @param {Element} below */
function fraction(above, below) {
  const [many, part] = [inWords(above), PARTS[Number(below.textContent)]];
  if (part && /^\d+$/.test(many)) {
    if (many === '1') return `1 ${part}`;
    return `${many} ${part === 'half' ? 'halves' : `${part}s`}`;
  }
  return isShort(above) && isShort(below)
    ? `${many} over ${inWords(below)}`
    : `the fraction ${many}, over ${inWords(below)}, end of fraction,`;
}

/**
 * Several parts beside each other. Parentheses are said only where they matter.
 * @param {Element[]} all
 * @returns {string}
 */
function row(all) {
  const parts = all.flatMap((part) =>
    part.localName === 'mrow' && part.firstElementChild?.textContent === '('
      ? [...part.children]
      : [part],
  );
  const said = [];
  for (let at = 0; at < parts.length; at += 1) {
    const part = parts[at];
    const before = parts[at - 1];
    const text = part.textContent || '';
    if (part.localName === 'mfrac' && before?.localName === 'mn') said.push('and');
    if (part.localName !== 'mo' || text !== '(') {
      said.push(inWords(part));
      continue;
    }
    let end = at + 1;
    for (let depth = 1; end < parts.length; end += 1) {
      const sign = parts[end].localName === 'mo' ? parts[end].textContent : '';
      depth += sign === '(' ? 1 : sign?.startsWith(')') ? -1 : 0;
      if (!depth) break;
    }
    const inside = parts.slice(at + 1, end);
    if (before && /^[fghFGP]?′*$/.test(`${before.textContent === '\u2061' ? '' : before.textContent}`)) {
      said.push('of');
    } else if (before && (before.localName !== 'mo' || before.textContent === ')')) said.push('times');
    const isOne =
      (inside.length === 1 && isShort(inside[0])) ||
      (inside.length === 2 && inside[0].textContent === '−' && isShort(inside[1]));
    if (isOne && end < parts.length) said.push(row(inside));
    else said.push('open parenthesis', row(inside), end < parts.length ? 'close parenthesis' : '');
    at = end;
  }
  return said.filter(Boolean).join(' ');
}

/** @param {Element} exponent */
function power(exponent) {
  const words = inWords(exponent);
  if (words === '2') return 'squared';
  if (words === '3') return 'cubed';
  if (exponent.localName === 'mo') return words;
  return `to the power of ${words}${isShort(exponent) ? '' : ', '}`;
}

/** @param {Element} node @returns {string} */
function inWords(node) {
  const parts = [...node.children];
  const [first, second, third] = parts;
  const text = (node.textContent || '').trim();
  switch (node.localName) {
    case 'mo':
      if (node.getAttribute('form') === 'prefix' && text === '−') return 'negative';
      if (/^′+$/.test(text)) return [...text].map(() => 'prime').join(' ');
      return SAID.get(text) ?? text;
    case 'mi':
      return SAID.get(text) ?? text;
    case 'mn':
      return text.replace(/\.$/, ' point');
    case 'mtext':
      return text;
    case 'mfrac':
      return fraction(first, second);
    case 'msqrt':
      return `the square root of ${inWords(first)}${isShort(first) ? '' : ', end of root,'}`;
    case 'mroot': {
      const degree = inWords(second);
      const which = degree === '3' ? 'cube root' : `root number ${degree}`;
      return `the ${which} of ${inWords(first)}${isShort(first) ? '' : ', end of root,'}`;
    }
    case 'msup':
      return `${inWords(first)} ${power(second)}`;
    case 'msub':
      // CO₂ is said "CO 2", and a₁ "a sub 1".
      if (text.startsWith('log')) return `log base ${inWords(second)} of`;
      return `${inWords(first)}${first.localName === 'mtext' ? '' : ' sub'} ${inWords(second)}`;
    case 'msubsup':
      return first.textContent === '∫'
        ? `the integral from ${inWords(second)} to ${inWords(third)} of`
        : `${inWords(first)} sub ${inWords(second)} ${power(third)}`;
    case 'munderover':
      return `${inWords(first)} from ${inWords(second)} to ${inWords(third)} of`;
    case 'munder':
      return first.localName === 'mo' ? `${inWords(first)} for ${inWords(second)} of` : inWords(first);
    case 'mover':
      return second.textContent === '→' ? `vector ${inWords(first)}` : inWords(first);
    case 'mtr':
      return `${row(parts)}.`;
    default: {
      const line = /^(over|under)line$/.exec(node.getAttribute('class') || '');
      if (!line) return row(parts);
      return `${row(parts)} with a line ${line[1] === 'over' ? 'above' : 'below'}`;
    }
  }
}

/** A formula as a person would read it to somebody. @param {Element} math */
export const spoken = (math) =>
  inWords(math)
    .replace(/\s+/g, ' ')
    .replace(/,?\s*,/g, ',')
    .replace(/\s+([,.])/g, '$1')
    .replace(/[,\s]+$/, '')
    .trim();
