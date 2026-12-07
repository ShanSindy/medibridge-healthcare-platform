/**
 * Demo/API separation in the production build output.
 *
 * - The synthetic clinical datasets (src/data/demo) must not be in an API-mode build. Every emitted
 *   file is searched for values written only in the dataset source; there are no exceptions.
 * - The educational FHIR and HL7 examples (src/content/examples.ts) are documentation shown in both
 *   modes. They are kept distinguishable by construction: they share no value with the datasets, use
 *   their own placeholder namespace, and no data path (services, API layer, hooks) imports them, so
 *   they can never be returned as an API result or substituted for a failed request.
 * - Controls: the demo build must contain every dataset value (the search works), and a deliberate
 *   leak (the datasets bundled into an API-mode entry) must be detected.
 */
import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, relative } from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

const root = import.meta.dirname
const src = join(root, 'src')
const workDir = mkdtempSync(join(tmpdir(), 'medibridge-build-separation-'))
const VITE = join(root, 'node_modules', 'vite', 'bin', 'vite.js')

const read = (...parts: string[]) => readFileSync(join(...parts), 'utf8')
const matches = (text: string, pattern: RegExp) => [...text.matchAll(pattern)].map((match) => match[1])

/** Values written literally in the dataset source. MRNs and emails come from templates, so they are not used. */
const MARKERS = [
  // Patient seeds: ['First', 'Last', 'YYYY-MM-DD', ...] - the birth dates.
  ...matches(read(src, 'data', 'demo', 'patients.ts'), /^ {2}\['[^']+', '[^']+', '(\d{4}-\d{2}-\d{2})'/gm),
  // Provider seeds: ['Dr.', 'First', 'Last', ...] - the surnames.
  ...matches(read(src, 'data', 'demo', 'providers.ts'), /^ {2}\['[^']*', '[^']+', '([^']+)'/gm),
  // Activity feed entries.
  ...matches(read(src, 'data', 'demo', 'activity.ts'), /description: '([^']+)'/g),
]

/** A marker as a string literal in any quoting style, so a short surname cannot match inside other code. */
const literal = (text: string, marker: string) =>
  [`"${marker}"`, `'${marker}'`, `\`${marker}\``].some((quoted) => text.includes(quoted))

const found = (output: Map<string, string>) =>
  [...new Set(MARKERS)].filter((marker) => [...output.values()].some((text) => literal(text, marker)))

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile() && /\.(ts|tsx)$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name))
    .map((entry) => join(entry.parentPath, entry.name))
}

function emittedText(dir: string): Map<string, string> {
  const files = readdirSync(dir, { recursive: true, withFileTypes: true }).filter(
    (entry) => entry.isFile() && /\.(js|html|css|json|map)$/.test(entry.name),
  )
  return new Map(files.map((entry) => [join(entry.parentPath, entry.name), read(entry.parentPath, entry.name)]))
}

function viteBuild(name: string, args: string[], env: Record<string, string> = {}): Map<string, string> {
  const outDir = join(workDir, name)
  const result = spawnSync(process.execPath, [VITE, 'build', ...args, '--outDir', outDir, '--emptyOutDir', '--logLevel', 'error'], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, ...env },
  })
  if (result.status !== 0) throw new Error(`vite build (${name}) failed:\n${result.stderr}`)
  return emittedText(outDir)
}

const appBuild = (dataSource: 'api' | 'demo') =>
  viteBuild(dataSource, [], { VITE_DATA_SOURCE: dataSource, VITE_API_BASE_URL: '/api' })

/** Builds a one-file entry with the given data-source constant, outside the app. */
function entryBuild(name: string, code: string, dataSource: 'api' | 'demo'): Map<string, string> {
  const dir = join(workDir, `${name}-src`)
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, 'index.html'), '<!doctype html><script type="module" src="./entry.ts"></script>')
  writeFileSync(join(dir, 'entry.ts'), code)
  writeFileSync(
    join(dir, 'vite.config.mjs'),
    `export default { root: ${JSON.stringify(dir)}, configFile: false, define: { __MEDIBRIDGE_DATA_SOURCE__: ${JSON.stringify(JSON.stringify(dataSource))} } }`,
  )
  return viteBuild(name, ['--config', join(dir, 'vite.config.mjs')])
}

const demoModule = (file: string) => JSON.stringify(join(src, 'data', 'demo', file).replace(/\\/g, '/'))

let apiOutput: Map<string, string>
let demoOutput: Map<string, string>

beforeAll(() => {
  apiOutput = appBuild('api')
  demoOutput = appBuild('demo')
}, 240_000)

afterAll(() => {
  rmSync(workDir, { recursive: true, force: true })
})

describe('educational examples are distinct from the clinical datasets', () => {
  const examplesFile = join(src, 'content', 'examples.ts')
  const examples = read(examplesFile)
  const datasets = ['patients.ts', 'providers.ts', 'appointments.ts', 'activity.ts'].map((file) =>
    read(src, 'data', 'demo', file),
  )

  it('share no dataset value and keep to their own placeholder namespace', () => {
    expect(MARKERS.filter((marker) => examples.includes(marker))).toEqual([])
    expect(examples).not.toMatch(/DEMO/)
    for (const dataset of datasets) expect(dataset).not.toMatch(/EXAMPLE|\bExample\b/)
  })

  it('are imported only by the two documentation pages, never by a data path', () => {
    const importers = sourceFiles(src)
      .filter((file) => file !== examplesFile && /from '[./]*content\/examples'/.test(read(file)))
      .map((file) => relative(src, file).replace(/\\/g, '/'))
      .sort()
    expect(importers).toEqual(['pages/FhirExplorerPage.tsx', 'pages/Hl7IntegrationPage.tsx'])
  })

  it('never reach a page through the data loader or a service', () => {
    for (const dir of ['services', 'api', 'data', 'hooks', 'auth']) {
      for (const file of sourceFiles(join(src, dir))) expect(read(file)).not.toMatch(/content\/examples/)
    }
  })
})

describe('production build separation', () => {
  it('has enough distinctive dataset values to be meaningful', () => {
    expect(new Set(MARKERS).size).toBeGreaterThanOrEqual(40)
  })

  it('the demo build contains every dataset value (positive control)', () => {
    expect(found(demoOutput)).toEqual([...new Set(MARKERS)])
  })

  it('the API build contains none of them, with no exceptions', () => {
    expect(found(apiOutput)).toEqual([])
  })

  it('the API build keeps the educational examples, labelled, and has no path to the datasets', () => {
    const api = [...apiOutput.values()].join('\n')
    expect(api).toContain('EXAMPLE-0001')
    expect(api).toContain('educational example')
    expect(api).toContain('Demo data is not included in this build.')
    expect(apiOutput.size).toBeLessThan(demoOutput.size)
  })

  it('detects a leak: the datasets bundled into an API-mode entry are found (negative control)', () => {
    const leaked = entryBuild('leak', `import * as data from ${demoModule('index.ts')}\n;(globalThis as any).leak = data\n`, 'api')
    expect(found(leaked)).toEqual([...new Set(MARKERS)])
  }, 120_000)

  it('the loader alone drops the datasets in API mode and keeps them in demo mode', () => {
    const code = `import { loadDemoData } from ${demoModule('load.ts')}\n;(globalThis as any).load = loadDemoData\n`
    expect(found(entryBuild('loader-api', code, 'api'))).toEqual([])
    expect(found(entryBuild('loader-demo', code, 'demo'))).toEqual([...new Set(MARKERS)])
  }, 120_000)
})
