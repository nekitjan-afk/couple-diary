const { existsSync, readFileSync } = require('fs');

// The bot does not store its public address in the repo.
// It reads WEBAPP_URL at runtime. The shell uses that same value:
// the WEBAPP_URL environment variable, or the first real line of native.url.
function webAppUrl() {
  const fromEnv = (process.env.WEBAPP_URL || '').trim();
  if (fromEnv) return fromEnv;
  if (!existsSync('native.url')) return '';
  const line = readFileSync('native.url', 'utf8')
    .split(/\r?\n/)
    .map((item) => item.trim())
    .find((item) => item && !item.startsWith('#'));
  return line || '';
}

const url = webAppUrl();
const config = {
  appId: 'app.couplediary',
  appName: 'Couple Dairy',
  webDir: 'www',
};

if (url) {
  let hostname = '';
  try {
    hostname = new URL(url).hostname;
  } catch (error) {
    throw new Error('WEBAPP_URL / native.url must be an absolute http(s) address');
  }
  config.server = {
    url,
    cleartext: url.startsWith('http://'),
    androidScheme: 'https',
    allowNavigation: hostname ? [hostname] : [],
  };
}

module.exports = config;
