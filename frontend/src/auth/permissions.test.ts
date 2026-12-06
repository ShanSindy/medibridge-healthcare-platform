import { describe, expect, it } from 'vitest'
import backendPermissions from '../../../permissions.py?raw'
import { parsePermissionsSource, UnsupportedPermissionsSource } from '../test/pythonPermissions'
import { hasPermission, isRole, PERMISSIONS, ROLES, rolesWith, type Permission } from './permissions'

describe('permission mirror', () => {
  it('matches the backend permissions.py exactly (permissions, roles and order)', () => {
    const backend = parsePermissionsSource(backendPermissions)
    const mirror = Object.fromEntries(Object.entries(PERMISSIONS).map(([name, roles]) => [name, [...roles]]))
    expect(mirror).toEqual(backend)
    expect(Object.keys(mirror)).toEqual(Object.keys(backend))
  })

  it('uses only roles the mirror declares', () => {
    const backend = parsePermissionsSource(backendPermissions)
    const used = new Set(Object.values(backend).flat())
    expect([...used].sort()).toEqual([...ROLES].sort())
  })

  it('detects a change to permissions.py', () => {
    const changed = backendPermissions.replace('"audit:read": ("admin",)', '"audit:read": ("admin", "clinician")')
    expect(changed).not.toBe(backendPermissions)
    const mirror = Object.fromEntries(Object.entries(PERMISSIONS).map(([name, roles]) => [name, [...roles]]))
    expect(mirror).not.toEqual(parsePermissionsSource(changed))
  })
})

describe('hasPermission (fails closed)', () => {
  it.each(Object.entries(PERMISSIONS).flatMap(([permission, roles]) =>
    ROLES.map((role) => [role, permission, (roles as readonly string[]).includes(role)] as const),
  ))('%s / %s -> %s', (role, permission, expected) => {
    expect(hasPermission(role, permission as Permission)).toBe(expected)
  })

  it.each([undefined, null, '', 'Admin', 'ADMIN', ' admin', 'superuser', 'root', 'hasOwnProperty', 42, {}])(
    'denies an unrecognised role (%s)',
    (role) => {
      for (const permission of Object.keys(PERMISSIONS) as Permission[]) {
        expect(hasPermission(role, permission)).toBe(false)
      }
    },
  )

  it('denies an unknown permission, including inherited object keys', () => {
    for (const permission of ['patients:delete', 'toString', '__proto__', 'constructor']) {
      expect(hasPermission('admin', permission as Permission)).toBe(false)
      expect(rolesWith(permission as Permission)).toEqual([])
    }
  })

  it('recognises exactly the four backend roles', () => {
    expect(ROLES.filter(isRole)).toEqual(['admin', 'clinician', 'scheduler', 'viewer'])
    expect(isRole('auditor')).toBe(false)
  })
})

describe('parsePermissionsSource (fails closed on unsupported definitions)', () => {
  const literal = 'PERMISSIONS = {\n    "a:read": ("admin",),\n    "b:read": (\n        "admin",\n        "viewer",\n    ),\n}\n'
  const signature = 'def get_allowed_roles(permission: str) -> tuple[str, ...]:\n'
  const check = '    if permission not in PERMISSIONS:\n        raise ValueError(f"Unknown permission: {permission}")\n'
  const read = '    return PERMISSIONS[permission]\n'
  const fn = `\n\n${signature}    """Return roles."""\n\n${check}\n${read}`
  /** The smallest accepted source; every rejection case below changes only one thing in it. */
  const valid = `${literal}${fn}`

  it('reads the supported literal form', () => {
    expect(parsePermissionsSource(valid)).toEqual({ 'a:read': ['admin'], 'b:read': ['admin', 'viewer'] })
  })

  it('accepts a module docstring, comments and a comment after the literal', () => {
    const decorated = `"""Roles."""\n\n# map\n${valid.replace('}\n', '}  # role map\n')}`
    expect(parsePermissionsSource(decorated)).toEqual({ 'a:read': ['admin'], 'b:read': ['admin', 'viewer'] })
  })

  it.each([
    ['without get_allowed_roles', literal],
    ['with the return line deleted', `${literal}\n\n${signature}${check}`],
    ['with only the raise line', `${literal}\n\n${signature}        raise ValueError(f"Unknown permission: {permission}")\n`],
    ['with the lines out of order', `${literal}\n\n${signature}${read}${check}`],
    ['defined twice', `${valid}\n\n${signature}${check}`],
    ['defined twice, complete both times', `${valid}${fn}`],
    ['defined before the literal', `${signature}${check}${read}\n${literal}`],
    ['with an extra statement in its body', `${literal}\n\n${signature}    permission = "a:read"\n${check}${read}`],
  ])('rejects get_allowed_roles %s', (_name, source) => {
    expect(() => parsePermissionsSource(source)).toThrow(UnsupportedPermissionsSource)
  })

  it.each([
    ['no assignment', 'X = {}'],
    ['two assignments', `${valid}PERMISSIONS = {}\n`],
    ['a later item assignment', `${valid}PERMISSIONS["c:read"] = ("admin",)\n`],
    ['a later update call', `${valid}PERMISSIONS.update({})\n`],
    ['an augmented assignment', `${valid}PERMISSIONS |= {}\n`],
    ['a deletion', `${valid}del PERMISSIONS["a:read"]\n`],
    ['a comment in the literal', valid.replace('"a:read"', '# note\n    "a:read"')],
    ['single quotes', valid.replace('"admin",)', "'admin',)")],
    ['a string, not a tuple', valid.replace('("admin",)', '("admin")')],
    ['an empty tuple', valid.replace('("admin",)', '()')],
    ['a list instead of a tuple', valid.replace('("admin",)', '["admin"]')],
    ['a duplicate permission', valid.replace('"b:read"', '"a:read"')],
    ['a duplicate role', valid.replace('"viewer"', '"admin"')],
    ['a name reference', valid.replace('("admin",)', 'ADMIN_ROLES')],
    ['an expression', valid.replace('("admin",)', '("admin",) + ("viewer",)')],
    ['an escape sequence', valid.replace('"admin",)', '"adm\\u0069n",)')],
    ['upper-case text', valid.replace('"admin",)', '"Admin",)')],
    ['a dict comprehension', 'PERMISSIONS = {k: v for k, v in X}\n'],
    ['an unclosed literal', 'PERMISSIONS = {\n    "a:read": ("admin",),\n'],
    ['a dict union after the literal', valid.replace('}\n', '} | {"a:read": ("viewer",)}\n')],
    ['a conditional expression after the literal', valid.replace('}\n', '} if DEBUG else {}\n')],
    ['a method call after the literal', valid.replace('}\n', '}.copy()\n')],
    ['an indented conditional redefinition', `${valid}if DEBUG:\n    PERMISSIONS = {"a:read": ("viewer",)}\n`],
    ['a redefinition inside try', `${valid}try:\n    PERMISSIONS = {}\nexcept Exception:\n    pass\n`],
    ['an annotated redefinition', `${valid}PERMISSIONS: dict = {}\n`],
    ['a rebinding from itself', `${valid}PERMISSIONS = PERMISSIONS\n`],
    ['a rebinding through globals()', `${valid}globals()["PERMISSIONS"] = {}\n`],
    ['a rebinding through setattr()', `${valid}import sys\nsetattr(sys.modules[__name__], "PERMISSIONS", {})\n`],
    ['an unexpected read of PERMISSIONS', `${valid}OTHER = PERMISSIONS\n`],
    ['a star import after the literal', `${valid}from roles import *\n`],
    ['a rebinding through __dict__', `${valid}import sys\nsys.modules[__name__].__dict__["PERMIS" + "SIONS"] = {}\n`],
    ['a rebinding through sys.modules', `${valid}import sys\nsys.modules[__name__].PERMISSIONS = {}\n`],
    ['a rebinding through delattr()', `${valid}import sys\ndelattr(sys.modules[__name__], "PERMIS" + "SIONS")\n`],
    ['a reload through importlib', `${valid}import importlib\n`],
    ['a literal hidden in a docstring', `"""\n${valid}"""\n`],
    ['a literal hidden in a docstring, with a star import', `"""\n${valid}"""\nfrom roles import *\n`],
    ["a literal hidden in a ''' string", `X = '''\n${valid}'''\n`],
    ['a full-width (NFKC) rebinding', `${valid}ＰＥＲＭＩＳＳＩＯＮＳ = {}\n`],
    ['a carriage return ending a comment line', `${valid}# note\rPERMISSIONS = {}\n`],
    ['an aliased sys.modules rebinding', `${valid}from sys import modules\nmodules[__name__].__setattr__("PERMIS" + "SIONS", {})\n`],
    ['an aliased sys import', `${valid}import sys as s\ns.modules[__name__].__setattr__("PERMIS" + "SIONS", {})\n`],
    ['a frame globals rebinding', `${valid}import sys\nsys._getframe(0).f_globals["PERMIS" + "SIONS"] = {}\n`],
    ['any other import', `${valid}import os\n`],
    ['a tab-indented line', `${valid}def f():\n\treturn 1\n`],
    ['a multi-line docstring', `"""Roles.\n\nMore."""\n${valid}`],
    ['a different get_allowed_roles body', `${valid}def get_allowed_roles(permission: str) -> tuple[str, ...]:\n    return ("admin",)\n`],
    ['an unclosed string', `${valid}X = "open\n`],
  ])('rejects %s', (_name, source) => {
    expect(() => parsePermissionsSource(source)).toThrow(UnsupportedPermissionsSource)
  })
})
