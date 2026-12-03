const api = require('./utils/api');

App({
  globalData: {
    user: null,
    // Shown by the detail page before its own request completes
    currentRemind: null,
    // Reminds may have been changed in the detail page, or created in the official account meanwhile
    listDirty: false
  },

  onLaunch() {
    this.globalData.user = api.getUser();
  },

  onShow() {
    this.globalData.listDirty = true;
  },

  // A stale share or a page removed in a later version lands here instead of a blank error screen
  onPageNotFound() {
    wx.switchTab({ url: '/pages/list/list' });
  },

  userID() {
    const user = this.globalData.user || api.getUser();
    return user ? user.id : null;
  }
});
