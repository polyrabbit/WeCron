const { baseUrl } = require('../config');
const theme = require('./theme');

const TOKEN_KEY = 'wecron_token';
const USER_KEY = 'wecron_user';

let loginPromise = null;
let loadingCount = 0;
let loadingTimer = null;

class ApiError extends Error {
  constructor(statusCode, data) {
    super((data && data.detail) || ('HTTP ' + statusCode));
    this.statusCode = statusCode;
    this.data = data || {};
    this.code = this.data.code;
  }
}

function getToken() {
  return wx.getStorageSync(TOKEN_KEY);
}

function getUser() {
  return wx.getStorageSync(USER_KEY) || null;
}

function clearLogin() {
  wx.removeStorageSync(TOKEN_KEY);
}

function absUrl(url) {
  return /^https?:\/\//.test(url) ? url : baseUrl + url;
}

// Only show the loading toast for requests longer than 500ms
function showLoading() {
  loadingCount += 1;
  if (loadingCount === 1) {
    loadingTimer = setTimeout(() => {
      wx.showLoading({ title: '数据加载中', mask: true });
      loadingTimer = 'shown';
    }, 500);
  }
}

function hideLoading() {
  loadingCount = Math.max(0, loadingCount - 1);
  if (loadingCount === 0) {
    if (loadingTimer === 'shown') {
      wx.hideLoading();
    } else {
      clearTimeout(loadingTimer);
    }
    loadingTimer = null;
  }
}

function rawRequest({ url, method = 'GET', data, header = {}, timeout = 15000 }) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: absUrl(url),
      method,
      data,
      header: Object.assign({ 'Content-Type': 'application/json' }, header),
      // Long enough for a slow mobile network, short enough that a dead request doesn't hang the page
      timeout,
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
        } else {
          reject(new ApiError(res.statusCode, res.data));
        }
      },
      fail(err) {
        reject(new ApiError(0, { detail: err.errMsg }));
      }
    });
  });
}

function wxLogin() {
  return new Promise((resolve, reject) => {
    wx.login({
      success: (res) => (res.code ? resolve(res.code) : reject(new ApiError(0, { detail: res.errMsg }))),
      fail: (err) => reject(new ApiError(0, { detail: err.errMsg }))
    });
  });
}

// Concurrent callers share the same login
function login() {
  if (!loginPromise) {
    loginPromise = wxLogin()
      // The server calls WeChat with a 10s timeout of its own, leave room for it
      .then((code) => rawRequest({ url: '/miniprogram/login', method: 'POST', data: { code }, timeout: 30000 }))
      .then((resp) => {
        wx.setStorageSync(TOKEN_KEY, resp.token);
        wx.setStorageSync(USER_KEY, resp.user);
        getApp().globalData.user = resp.user;
        return resp;
      })
      .catch((err) => {
        // Errors without a meaning of their own, e.g. a 404 here is not a missing remind
        if (!err.code) err.code = 'login_failed';
        throw err;
      })
      .finally(() => {
        loginPromise = null;
      });
  }
  return loginPromise;
}

function ensureLogin() {
  return getToken() ? Promise.resolve() : login();
}

function showError(err) {
  let title = '哎呀，出错啦！！！';
  let content = '请稍候再试~';
  if (err.statusCode === 0) {
    // err.message holds wx.request's own text, e.g. "request:fail timeout", which means nothing to a user
    title = '网络连接失败';
    content = '请检查网络后重试';
  } else if (err.code === 'login_failed') {
    title = '登录失败';
    content = '请稍后再试';
  } else if (err.code === 'not_subscribed') {
    title = '需要先关注公众号';
    content = '请关注公众号「微定时WeCron」后再试';
  } else if (err.code === 'not_configured') {
    title = '服务暂不可用';
    content = '请稍后再试';
  } else if (err.statusCode === 404) {
    title = '没找到这个提醒';
    content = '它是不是被删了，或者你进错了地方？';
  } else if (err.statusCode === 403) {
    title = '没有权限';
    content = '亲，你不能这样做哦';
  } else if (err.statusCode >= 500) {
    title = '服务器忙';
    content = '请稍后再试';
  } else if (err.statusCode === 400 && err.data) {
    // DRF validation errors
    const messages = [].concat(...Object.values(err.data).map((v) => [].concat(v)));
    if (messages.length) content = messages.join('\n');
  }
  wx.showModal({
    title,
    content,
    showCancel: false,
    confirmText: '知道了'
  });
}

// Logs in on demand and retries once if the token is rejected.
// options.silent: no loading toast or error alert
// options.subscriptionGuide: the page handles not_subscribed with an inline guide
function request(options) {
  const { silent, subscriptionGuide } = options;
  if (!silent) showLoading();
  // Remember the token used, so a late 401 of an old token can't clear a fresh one
  let usedToken = null;
  const send = () => {
    usedToken = getToken();
    return rawRequest(Object.assign({}, options, {
      header: Object.assign({ Authorization: 'Token ' + usedToken }, options.header)
    }));
  };
  return ensureLogin()
    .then(send)
    .catch((err) => {
      // Only a rejected token is worth a retry, replaying a write after any other error can duplicate it
      if (err.statusCode !== 401) throw err;
      if (usedToken && usedToken === getToken()) clearLogin();
      // Every request rejected at the same time waits for the same login
      return ensureLogin().then(send);
    })
    .catch((err) => {
      const handled = subscriptionGuide && err.code === 'not_subscribed';
      if (!handled) console.error('[api]', options.method || 'GET', options.url, err.statusCode, err.message);
      if (!silent && !handled) showError(err);
      throw err;
    })
    .finally(() => {
      if (!silent) hideLoading();
    });
}

// Deletes one's own remind or quits a subscribed one after confirming, resolves to whether it is done
function confirmRemove(id, isOwner) {
  return new Promise((resolve) => wx.showModal({
    title: isOwner ? '确认删除？' : '确认退出？',
    content: isOwner ? '' : '退出后将不再收到这条提醒',
    confirmColor: theme.colors().positive,
    success: (res) => resolve(res.confirm),
    fail: () => resolve(false)
  })).then((confirmed) => confirmed && request({ url: '/reminds/api/v2/' + id + '/', method: 'DELETE' }).then(() => {
    wx.showToast({ title: isOwner ? '删除成功' : '已退出' });
    return true;
  }));
}

module.exports = {
  getUser,
  // Recheck with WeChat rather than accepting a cached token. The guide owns feedback.
  checkSubscription: login,
  confirmRemove,
  getList: (url, options) => request(Object.assign({ url: url || '/reminds/api/v2/', subscriptionGuide: true }, options)),
  get: (id, options) => request(Object.assign({ url: '/reminds/api/v2/' + id + '/', subscriptionGuide: true }, options)),
  update: (id, payload) => request({ url: '/reminds/api/v2/' + id + '/', method: 'PATCH', data: payload }),
  subscribe: (id) => request({ url: '/reminds/api/v2/' + id + '/subscribe/', method: 'POST' }),
  getProfile: (options) => request(Object.assign({ url: '/profile/api/', subscriptionGuide: true }, options)),
  updateProfile: (payload) => request({ url: '/profile/api/', method: 'PATCH', data: payload })
};
