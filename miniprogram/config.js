// Review builds also use develop; default to production and keep config.local.js out of uploads.
const BASE_URL = 'https://wecron.betacat.io';

// Public account identifiers, not credentials. originalId is the gh_… ID from
// the official account's Settings → Account info (not its AppID or display name).
// Without it, the guide offers copy-and-search instead of a broken jump button.
const OFFICIAL_ACCOUNT = {
  name: '微定时WeCron',
  originalId: 'gh_f5565045f304'
};

// Banner ad unit IDs, empty to disable
const AD_UNITS = {
  list: '',
  detail: '',
  settings: ''
};

// Local debugging only, e.g. { baseUrl: 'http://localhost:8000' }.
// This optional file is gitignored and excluded from preview/upload packages.
let local = {};
try {
  local = require('./config.local');
} catch (e) {
  // No local overrides
}

function getEnvVersion() {
  try {
    return wx.getAccountInfoSync().miniProgram.envVersion || 'release';
  } catch (e) {
    return 'release';
  }
}

const envVersion = getEnvVersion();

module.exports = {
  baseUrl: (envVersion === 'develop' && local.baseUrl) || BASE_URL,
  officialAccount: OFFICIAL_ACCOUNT,
  adUnits: AD_UNITS
};
