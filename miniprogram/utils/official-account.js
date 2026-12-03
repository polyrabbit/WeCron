const { officialAccount } = require('../config');

let opening = false;

// Opens the official account's profile and returns whether it took over, so callers can only
// wait on a call they actually started. The default failure points the user at a search instead.
function openAccount({ fail, complete } = {}) {
  if (opening) return false;
  const onFail = fail || (() => wx.showToast({ title: '请在微信搜索「' + officialAccount.name + '」', icon: 'none' }));
  if (!openAccount.canOpen) {
    onFail();
    return false;
  }
  opening = true;
  wx.openOfficialAccountProfile({
    username: officialAccount.originalId,
    // The user dismissing the profile is not a failure
    fail: (err) => {
      if (!/cancel/i.test(err.errMsg || '')) onFail();
    },
    complete: () => {
      opening = false;
      if (complete) complete();
    }
  });
  return true;
}

openAccount.canOpen = !!officialAccount.originalId && typeof wx.openOfficialAccountProfile === 'function';

module.exports = openAccount;
