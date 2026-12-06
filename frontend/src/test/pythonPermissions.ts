/**
 * Reads the PERMISSIONS map from the backend's `permissions.py` as text, for the drift
 * test. It never executes Python. It accepts exactly one literal form:
 *
 *   PERMISSIONS = {
 *       "permission:name": ("role", "role", ...),
 *       ...
 *   }
 *
 * at column 0, with double-quoted strings of lower-case letters, digits, underscores and
 * colons, one-element tuples written with their trailing comma, and optional trailing
 * commas. Everything else is rejected, so the test fails instead of comparing against a
 * map it may have misread:
 * - any character other than printable ASCII and newlines (Python normalizes Unicode
 *   identifiers, so a full-width name would rebind PERMISSIONS; a lone carriage return
 *   would start a new line in Python but not here);
 * - anything else inside the literal (comments, other quotes, prefixes, escapes,
 *   expressions, names, lists, empty tuples, ("role") strings, duplicate keys or roles);
 * - anything after the closing brace on its line other than a comment;
 * - any line outside the literal that is not on a fixed allowlist: blank lines,
 *   comments, one-line docstrings, and the exact lines of get_allowed_roles. This is an
 *   allowlist on purpose: no import, assignment, call or other statement can rebind or
 *   alter PERMISSIONS, by name or indirectly, without the test failing. A legitimate
 *   change to permissions.py outside the literal therefore needs this list updated.
 *
 * It reads permissions.py only: a change made to the map from another module is
 * outside its view (the backend's own authorization tests cover behaviour).
 */

export class UnsupportedPermissionsSource extends Error {
  constructor(reason: string) {
    super(`permissions.py is not in the supported form: ${reason}`)
    this.name = 'UnsupportedPermissionsSource'
  }
}

type Token = { kind: 'string'; value: string } | { kind: 'punct'; value: '{' | '}' | '(' | ')' | ':' | ',' }

const ASSIGNMENT = /^PERMISSIONS = \{/m
const STRING = /^"([a-z0-9_:]+)"/
/** The only lines allowed outside the literal and get_allowed_roles (trailing spaces ignored). */
const ALLOWED_LINES = [/^$/, /^ *#.*$/, /^"""[^"\\]*"""$/]
/**
 * get_allowed_roles, which must follow the literal exactly once, complete and in this
 * order (blank lines and a one-line docstring allowed), so its result is PERMISSIONS[permission].
 */
const GET_ALLOWED_ROLES = new RegExp(
  [
    '^def get_allowed_roles\\(permission: str\\) -> tuple\\[str, \\.\\.\\.\\]:\\n',
    '(?: {4}"""[^"\\\\\\n]*"""\\n)?\\n*',
    ' {4}if permission not in PERMISSIONS:\\n',
    ' {8}raise ValueError\\(f"Unknown permission: \\{permission\\}"\\)\\n\\n*',
    ' {4}return PERMISSIONS\\[permission\\](?:\\n|$)',
  ].join(''),
  'gm',
)

export function parsePermissionsSource(source: string): Record<string, string[]> {
  const text = source.replace(/\r\n/g, '\n')
  if (!/^[\x20-\x7e\n]*$/.test(text)) {
    throw new UnsupportedPermissionsSource('only printable ASCII characters and newlines are supported')
  }
  const start = text.search(ASSIGNMENT)
  if (start === -1) throw new UnsupportedPermissionsSource('expected a top-level PERMISSIONS = { ... } assignment')
  const { tokens, end } = tokenize(text, text.indexOf('{', start))

  // The rest of the literal's last line joins the lines checked below, so only a comment
  // may follow the closing brace: `{...} | {...}` or `{...}.copy()` is rejected.
  const after = text.slice(end).replace(/ +$/gm, '')
  const functions = after.match(GET_ALLOWED_ROLES) ?? []
  if (functions.length !== 1) {
    throw new UnsupportedPermissionsSource('expected get_allowed_roles exactly once, complete and unchanged')
  }
  const outside = `${text.slice(0, start)}\n${after.replace(GET_ALLOWED_ROLES, '\n')}`.split('\n')
  for (const line of outside) {
    const trimmed = line.replace(/ +$/, '')
    if (!ALLOWED_LINES.some((allowed) => allowed.test(trimmed))) {
      throw new UnsupportedPermissionsSource(`unsupported line outside the literal: "${trimmed.trim().slice(0, 60)}"`)
    }
  }
  return parseDict(tokens)
}

/** Tokenizes from the opening brace at `from` to its matching closing brace; returns the index after it. */
function tokenize(source: string, from: number): { tokens: Token[]; end: number } {
  const text = source.slice(from)
  const tokens: Token[] = []
  let depth = 0
  let index = 0
  while (index < text.length) {
    const char = text[index]
    if (/\s/.test(char)) {
      index += 1
      continue
    }
    if ('{}():,'.includes(char)) {
      tokens.push({ kind: 'punct', value: char as '{' | '}' | '(' | ')' | ':' | ',' })
      if (char === '{') depth += 1
      if (char === '}') {
        depth -= 1
        if (depth === 0) return { tokens, end: from + index + 1 }
      }
      index += 1
      continue
    }
    const match = STRING.exec(text.slice(index))
    if (!match) throw new UnsupportedPermissionsSource(`unexpected text in the literal near "${text.slice(index, index + 12)}"`)
    tokens.push({ kind: 'string', value: match[1] })
    index += match[0].length
  }
  throw new UnsupportedPermissionsSource('the PERMISSIONS literal is not closed')
}

function parseDict(tokens: Token[]): Record<string, string[]> {
  let position = 0
  const next = () => tokens[position++]
  const peek = () => tokens[position]
  const expectPunct = (value: string) => {
    const token = next()
    if (!token || token.kind !== 'punct' || token.value !== value) {
      throw new UnsupportedPermissionsSource(`expected "${value}"`)
    }
  }

  const result: Record<string, string[]> = {}
  expectPunct('{')
  while (peek()?.kind !== 'punct' || peek()?.value !== '}') {
    const key = next()
    if (!key || key.kind !== 'string') throw new UnsupportedPermissionsSource('expected a permission name')
    if (Object.hasOwn(result, key.value)) throw new UnsupportedPermissionsSource(`duplicate permission "${key.value}"`)
    expectPunct(':')
    expectPunct('(')
    const roles: string[] = []
    let trailingComma = false
    while (peek()?.kind === 'string') {
      roles.push((next() as { value: string }).value)
      trailingComma = peek()?.kind === 'punct' && peek()?.value === ','
      if (trailingComma) next()
      else break
    }
    expectPunct(')')
    if (roles.length === 0) throw new UnsupportedPermissionsSource(`permission "${key.value}" has no roles`)
    // ("admin") is a string in Python, not a tuple: membership would match substrings.
    if (roles.length === 1 && !trailingComma) {
      throw new UnsupportedPermissionsSource(`permission "${key.value}" is a string, not a tuple`)
    }
    if (new Set(roles).size !== roles.length) {
      throw new UnsupportedPermissionsSource(`permission "${key.value}" lists a role twice`)
    }
    result[key.value] = roles
    if (peek()?.kind === 'punct' && peek()?.value === ',') next()
    else break
  }
  expectPunct('}')
  return result
}
