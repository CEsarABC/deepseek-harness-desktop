#!/usr/bin/env node
/**
 * Validate the curated plugin index with DSH's own format-1 parser.
 *
 * Resolution order: DSH_MARKET_INDEX_PARSER (a file path), a locally installed
 * @deepseek-ai/dsh-plugin-market-index, the DSH_INSTALL_DIR environment from a
 * DSH session, or the installation behind `dsh` on PATH.
 */
import { existsSync, readFileSync, realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const require = createRequire(import.meta.url)

function resolveParser() {
  const explicit = process.env.DSH_MARKET_INDEX_PARSER
  if (explicit) return explicit
  try {
    return require.resolve('@deepseek-ai/dsh-plugin-market-index')
  } catch {
    // Not installed in this checkout; try the running DSH installation next.
  }
  if (process.env.DSH_INSTALL_DIR) {
    try {
      return createRequire(join(process.env.DSH_INSTALL_DIR, 'package.json')).resolve(
        '@deepseek-ai/dsh-plugin-market-index',
      )
    } catch {
      // Fall through to PATH.
    }
  }
  const separator = process.platform === 'win32' ? ';' : ':'
  for (const directory of (process.env.PATH || '').split(separator).filter(Boolean)) {
    const candidate = join(directory, process.platform === 'win32' ? 'dsh.cmd' : 'dsh')
    if (!existsSync(candidate)) continue
    try {
      return createRequire(realpathSync(candidate)).resolve(
        '@deepseek-ai/dsh-plugin-market-index',
      )
    } catch {
      // Keep looking; another PATH entry may hold a usable DSH.
    }
  }
  return null
}

const parserPath = resolveParser()
if (!parserPath) {
  console.error(
    'validate_plugin_index: could not find @deepseek-ai/dsh-plugin-market-index.\n' +
      'Run inside a DSH session, set DSH_INSTALL_DIR, or install it with:\n' +
      '  npm install --no-save --no-package-lock --ignore-scripts ' +
      '@deepseek-ai/dsh-plugin-market-index@0.3.0-rc.4',
  )
  process.exit(2)
}

const { parseMarketIndex } = await import(pathToFileURL(parserPath).href)

const indexPath = resolve(process.argv[2] ?? 'docs/plugin-index/index.json')
const indexUrl =
  process.env.DSH_PLUGIN_INDEX_URL ??
  'https://cesarabc.github.io/deepseek-harness-desktop/plugin-index/index.json'
const value = JSON.parse(readFileSync(indexPath, 'utf8'))
const index = parseMarketIndex(value, indexUrl)

let failures = 0
const rawPlugins = new Map((value.plugins ?? []).map((plugin) => [plugin.name, plugin]))
for (const plugin of index.plugins) {
  const raw = rawPlugins.get(plugin.name)
  if (typeof raw?.icon === 'string' && !/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(raw.icon)) {
    const iconPath = resolve(dirname(indexPath), raw.icon)
    if (!existsSync(iconPath)) {
      console.error(`missing icon for ${plugin.name}: ${iconPath}`)
      failures += 1
    }
  }
  console.log(
    `${plugin.name}: ${plugin.versions.map((version) => version.version).join(', ')}`,
  )
}

if (failures > 0) process.exit(1)
console.log(
  `Validated ${index.plugins.length} plugin(s) from ${indexPath} as format 1.`,
)
