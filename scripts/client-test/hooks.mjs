// Module hook for scripts/client-test/register.mjs: app TypeScript under src/ is ESM, whatever package.json says.
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const SRC_URL = pathToFileURL(path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'src') + path.sep).href;

export async function load(url, context, nextLoad) {
  if (url.startsWith(SRC_URL) && url.endsWith('.ts')) {
    return nextLoad(url, { ...context, format: 'module-typescript' });
  }
  return nextLoad(url, context);
}
