// Loaded with `node --import` by `npm run test:client`. The root package.json says "type": "commonjs" (for
// babel.config.js, metro.config.js and friends), so Node would read the app's .ts files as CommonJS and fail
// on their import/export. This hook loads every .ts file under src/ as an ES module with its types stripped.
import { register } from 'node:module';

// The tests rely on Node stripping TypeScript types by default, which starts with Node 22.18.
const [major, minor] = process.versions.node.split('.').map(Number);
if (major < 22 || (major === 22 && minor < 18)) {
  console.error(
    `npm run test:client needs Node 22.18 or newer (TypeScript type stripping on by default); this is Node ${process.versions.node}.`,
  );
  process.exit(1);
}

register('./hooks.mjs', import.meta.url);
