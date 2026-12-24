#!/usr/bin/env node
// Refreshes the local code graph in graphify-out/ (git-ignored): `npm run graph:update`.
// Graphify parses code with tree-sitter and indexes Markdown headings; nothing leaves the machine:
// GRAPHIFY_BACKEND=none switches off every LLM pass. What is indexed: .graphifyignore (plus .gitignore).
// Binary: GRAPHIFY_BIN, else the venv D:\AI\venvs\graphify, else `graphify` on PATH. Setup: docs/DEV_TOOLS.md.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const VENV_BIN = process.platform === 'win32'
  ? 'D:\\AI\\venvs\\graphify\\Scripts\\graphify.exe'
  : '/opt/graphify/bin/graphify';
const bin = process.env.GRAPHIFY_BIN || (fs.existsSync(VENV_BIN) ? VENV_BIN : 'graphify');

const result = spawnSync(bin, ['update', '.', ...process.argv.slice(2)], {
  cwd: ROOT,
  stdio: 'inherit',
  env: { ...process.env, GRAPHIFY_BACKEND: 'none' },
});
if (result.error) {
  console.error(`graph:update: could not run ${bin} (${result.error.code}). Install Graphify: docs/DEV_TOOLS.md`);
  process.exit(1);
}
process.exit(result.status ?? 1);
