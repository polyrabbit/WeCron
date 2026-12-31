const api = require('../../utils/api');
const openProfile = require('../../utils/official-account');
const theme = require('../../utils/theme');
const fmt = require('../../utils/format');
const TIMEZONES = require('../../utils/timezones');

const DEFAULT_TZ = 'Asia/Shanghai';

const app = getApp();

Page({
  data: {
    profile: null,
    failed: false,
    avatar: '',
    nickname: '',
    nicknameState: wx.requirePrivacyAuthorize ? 'consent' : 'ready',
    hasMorningGreeting: false,
    notifySubscription: true,
    timezoneLabels: TIMEZONES.map((t) => t.label),
    timezoneIndex: 0,
    notSubscribed: false
  },

  onLoad() {
    // A native switch takes its colour as an attribute, not from CSS
    this.unwatchTheme = theme.watch(({ positive }) => this.setData({ switchColor: positive }));
    // Without consent WeChat silently treats a nickname input as a plain text field.
    if (wx.getPrivacySetting) {
      wx.getPrivacySetting({
        success: ({ needAuthorization }) => {
          if (!needAuthorization && this.data.nicknameState === 'consent') this.setData({ nicknameState: 'ready' });
        }
      });
    }
    this.load();
  },

  onUnload() {
    this.unwatchTheme();
  },

  onShow() {
    if (this.fromWebview) {
      this.fromWebview = false;
      this.load();
      app.globalData.listDirty = true;
      app.globalData.currentRemind = null;
      return;
    }
    // A failed first load would otherwise leave the page empty forever
    if (!this.data.profile && !this.data.notSubscribed && !this.loading) this.load();
  },

  load(event) {
    const silent = !!(event && event.detail && event.detail.silent);
    this.loading = true;
    this.setData({ failed: false });
    return api.getProfile({ silent })
      .then((profile) => {
        const tz = profile.timezone || DEFAULT_TZ;
        let timezoneIndex = TIMEZONES.findIndex((t) => t.value === tz);
        if (timezoneIndex < 0) timezoneIndex = TIMEZONES.findIndex((t) => t.value === DEFAULT_TZ);
        this.lastGreetingTime = profile.morning_greeting;
        this.confirmed = {
          nickname: profile.nickname || '',
          hasMorningGreeting: !!profile.morning_greeting,
          notifySubscription: !!profile.notify_subscription,
          timezoneIndex
        };
        this.setData({
          profile,
          notSubscribed: false,
          avatar: fmt.avatar(profile.headimgurl),
          nickname: profile.nickname || '',
          hasMorningGreeting: !!profile.morning_greeting,
          notifySubscription: !!profile.notify_subscription,
          timezoneIndex
        });
      })
      .catch((err) => this.setData({
        notSubscribed: err.code === 'not_subscribed',
        failed: err.code !== 'not_subscribed'
      }))
      .finally(() => {
        this.loading = false;
      });
  },

  lastGreetingTime: null,
  // Per field: the value the server last accepted, and the sequence number of the newest save
  confirmed: {},
  latest: {},
  seq: 0,

  // Saves one field, resolves to whether it succeeded. Requests are serialised so the server ends up with
  // the last choice, and a failure only reverts the field when no newer save of it is pending
  save(field, value, patch) {
    const seq = ++this.seq;
    this.latest[field] = seq;
    this.setData({ [field]: value });
    this.pending = (this.pending || Promise.resolve())
      .then(() => api.updateProfile(patch))
      .then(() => {
        this.confirmed[field] = value;
        if (this.latest[field] === seq) wx.showToast({ title: '已保存', icon: 'success' });
        return true;
      })
      .catch(() => {
        if (this.latest[field] === seq) this.setData({ [field]: this.confirmed[field] });
        return false;
      });
    return this.pending;
  },

  authorizeNickname() {
    wx.requirePrivacyAuthorize({
      success: () => this.setData({ nicknameState: 'ready' }, () => this.onNicknameFocus()),
      fail: () => wx.showToast({ title: '未获授权，无法使用微信昵称', icon: 'none' })
    });
  },

  onNicknameFocus() {
    this.setData({ nicknameState: 'editing' });
  },

  // WeChat reviews the nickname input after blur and clears it if rejected, only what passed is saved.
  // A review result can't tell which value it was for, so any edit while one is pending voids it.
  onNicknameBlur(e) {
    this.setData({ nicknameState: 'ready' });
    if (this.reviewing !== undefined) this.uncertain = true;
    const { nickname } = this.data;
    if (e.detail.value === nickname) return;

    const value = e.detail.value.trim();
    if (!value || value === nickname.trim()) {
      // Restore the displayed name even if clearing the field produces no review event.
      this.setData({ nickname });
      return;
    }
    this.reviewing = value;
  },

  onNicknameInput() {
    if (this.reviewing !== undefined) this.uncertain = true;
  },

  onNicknameReview(e) {
    const value = this.reviewing;
    const uncertain = this.uncertain;
    this.reviewing = undefined;
    this.uncertain = false;
    if (!e.detail.pass || uncertain) {
      this.setData({ nickname: this.data.nickname });
      if (!e.detail.pass && value !== undefined) wx.showToast({ title: '昵称未通过审核', icon: 'none' });
      return;
    }
    if (value === undefined) return;
    this.save('nickname', value, { nickname: value }).then((saved) => {
      if (!saved) return;
      // The list shows the nickname on every remind, it may already be on screen
      app.globalData.listDirty = true;
      const page = getCurrentPages().pop();
      if (page.route === 'pages/list/list') page.reload();
    });
  },

  // A tap event isn't an options object, keep the contract with the helper explicit
  openAccount() {
    openProfile();
  },

  openWeb() {
    this.fromWebview = true;
    wx.navigateTo({ url: '/pages/webview/webview' });
  },

  onMorningGreetingChange(e) {
    const on = e.detail.value;
    this.save('hasMorningGreeting', on, { morning_greeting: on ? (this.lastGreetingTime || '08:00') : null });
  },

  onNotifyChange(e) {
    const on = e.detail.value;
    this.save('notifySubscription', on, { notify_subscription: on });
  },

  onTimezoneChange(e) {
    const index = Number(e.detail.value);
    this.save('timezoneIndex', index, { timezone: TIMEZONES[index].value }).then((saved) => {
      if (!saved) return;
      app.globalData.listDirty = true;
      app.globalData.currentRemind = null;
    });
  }
});
