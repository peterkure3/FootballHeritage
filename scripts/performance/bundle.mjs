import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

const root = process.argv[2] ?? 'frontend/dist';
const files = fs.readdirSync(path.join(root, 'assets/js')).filter(file => file.endsWith('.js'));
const entry = files.find(file => /^index-/.test(file));
const contents = file => fs.readFileSync(path.join(root, 'assets/js', file));
console.log(JSON.stringify({
  jsFiles: files.length,
  totalJS: files.reduce((size, file) => size + contents(file).length, 0),
  entryBytes: contents(entry).length,
  entryGzip: zlib.gzipSync(contents(entry)).length,
  cssBytes: fs.readdirSync(path.join(root, 'assets/css')).filter(file => file.endsWith('.css'))
    .reduce((size, file) => size + fs.statSync(path.join(root, 'assets/css', file)).size, 0),
}, null, 2));
