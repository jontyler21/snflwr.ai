import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const svgPath = join(__dirname, '../public/og-image.svg');
const pngPath = join(__dirname, '../public/og-image.png');

const chrome = process.env.CHROME_BIN || 'google-chrome';

execFileSync(
  chrome,
  [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--hide-scrollbars',
    '--window-size=1200,630',
    `--screenshot=${pngPath}`,
    `file://${svgPath}`,
  ],
  { stdio: 'inherit' },
);

console.log(`Generated ${pngPath} (1200x630) from ${svgPath}`);
