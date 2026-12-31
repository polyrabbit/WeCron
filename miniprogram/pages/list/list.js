const api = require('../../utils/api');
const openProfile = require('../../utils/official-account');
const theme = require('../../utils/theme');
const fmt = require('../../utils/format');
const { nameOf } = require('../../utils/avatar');

const app = getApp();
const DELETE_BUTTON_RPX = 160;
// Pulling this far (px) and releasing loads the previous reminds
const REFRESHER_THRESHOLD = 50;

Page({
  data: {
    groups: [],
    loaded: false,
    failed: false,
    notSubscribed: false,
    hasPrevious: false,
    hasNext: false,
    refreshing: false,
    refresherThreshold: REFRESHER_THRESHOLD,
    // Pulled past the threshold, releasing loads
    pullReady: false,
    nextState: 'idle'
  },

  reminds: [],
  previousUrl: null,
  nextUrl: null,
  swipe: null,
  openKey: null,
  // Bumped on every reload, responses of older requests are dropped
  generation: 0,

  onLoad() {
    this.deleteWidth = wx.getWindowInfo().windowWidth / 750 * DELETE_BUTTON_RPX;
    this.unwatchTheme = theme.watch(({ background }) => this.setData({ refresherBackground: background }));
    this.reload();
  },

  onUnload() {
    this.unwatchTheme();
  },

  onShow() {
    // While the guide is visible, it owns the return-from-WeChat check.
    if (!this.data.notSubscribed && app.globalData.listDirty && this.data.loaded) this.reload();
  },

  reload(event) {
    const silent = !!(event && event.detail && event.detail.silent);
    // The current list stays as it is until the new one arrives, it is what the user sees and taps
    app.globalData.listDirty = false;
    const generation = ++this.generation;
    this.reloading = true;
    this.setData({ nextState: 'idle' });
    return api.getList(null, { silent })
      .then((page) => {
        if (generation !== this.generation) return;
        this.reminds = page.results;
        this.previousUrl = page.previous || null;
        this.nextUrl = page.next || null;
        this.setData({ notSubscribed: false, loaded: true, failed: false });
        this.render();
      })
      .catch((err) => {
        if (generation !== this.generation) return;
        this.setData({
          notSubscribed: err.code === 'not_subscribed',
          // Keep the page retryable, a failed load is not an empty list
          failed: err.code !== 'not_subscribed'
        });
      })
      .finally(() => {
        if (generation === this.generation) this.reloading = false;
      });
  },

  render() {
    const userID = app.userID();
    const reminds = this.reminds.map((r) => Object.assign({}, r, {
      timeText: fmt.formatTime(r.time),
      avatar: fmt.avatar(r.owner.headimgurl),
      repeatText: r.repeat_text || (fmt.getRepeat(r.rule) ? fmt.formatRepeat(r.rule) : ''),
      isOwner: r.owner.id === userID,
      ownerName: nameOf(r.owner, r.owner.id === userID, '好友'),
      offset: 0
    }));
    this.openKey = null;
    this.setData({
      groups: fmt.groupByDate(reminds),
      hasPrevious: !!this.previousUrl,
      hasNext: !!this.nextUrl
    });
  },

  // A tap event isn't an options object, keep the contract with the helper explicit
  openAccount() {
    openProfile();
  },

  retry() {
    this.setData({ failed: false });
    this.reload();
  },

  onRefresherPulling(e) {
    const ready = e.detail.dy >= REFRESHER_THRESHOLD;
    if (ready !== this.data.pullReady) this.setData({ pullReady: ready });
  },

  onRefresherRestore() {
    if (this.data.pullReady) this.setData({ pullReady: false });
  },

  onRefresherRefresh() {
    // The "earlier" button can be tapped again while its request is in flight
    if (this.data.refreshing) return;
    this.setData({ refreshing: true, pullReady: false });
    const done = () => this.setData({ refreshing: false });
    if (this.data.notSubscribed || !this.data.loaded || this.data.failed) {
      this.setData({ failed: false });
      this.reload().finally(done);
      return;
    }
    if (this.reloading) {
      done();
      return;
    }
    if (!this.previousUrl) {
      done();
      return;
    }
    const generation = this.generation;
    api.getList(this.previousUrl)
      .then((page) => {
        if (generation !== this.generation) return;
        this.reminds = page.results.concat(this.reminds);
        this.previousUrl = page.previous || null;
        this.render();
      })
      .catch(() => {
        // Keep the cursor, so pulling down again retries instead of ending the history
      })
      .finally(done);
  },

  onScrollToLower() {
    // After a failure, wait for an explicit retry instead of looping at the bottom.
    if (this.data.nextState === 'idle') this.loadNext();
  },

  loadNext() {
    if (!this.nextUrl || this.reloading || this.data.failed || this.data.nextState === 'loading') return;
    const generation = this.generation;
    this.setData({ nextState: 'loading' });
    return api.getList(this.nextUrl, { silent: true })
      .then((page) => {
        if (generation !== this.generation) return;
        this.reminds = this.reminds.concat(page.results);
        this.nextUrl = page.next || null;
        this.render();
        this.setData({ nextState: 'idle' });
      })
      .catch((err) => {
        if (generation !== this.generation) return;
        this.setData({ nextState: 'failed', notSubscribed: err.code === 'not_subscribed' });
      });
  },

  findRemind(id) {
    return this.reminds.find((r) => r.id === id);
  },

  viewDetail(e) {
    if (this.openKey) {
      this.closeSwipe();
      return;
    }
    const { id } = e.currentTarget.dataset;
    app.globalData.currentRemind = this.findRemind(id);
    wx.navigateTo({ url: '/pages/detail/detail?id=' + id });
  },

  deleteRemind(e) {
    const { id } = e.currentTarget.dataset;
    const remind = this.findRemind(id);
    if (!remind) return;
    api.confirmRemove(id, remind.owner.id === app.userID()).then((removed) => {
      if (!removed) {
        this.closeSwipe();
        return;
      }
      this.reminds = this.reminds.filter((r) => r.id !== id);
      this.render();
      // A list fetched before the deletion would bring it back
      if (this.reloading) this.reload();
    });
  },

  // Swipe left to reveal the delete button
  onTouchStart(e) {
    const { g, i } = e.currentTarget.dataset;
    const touch = e.touches[0];
    const key = g + '-' + i;
    if (this.openKey) this.closeSwipe();
    this.swipe = {
      g, i, key,
      x: touch.clientX,
      y: touch.clientY,
      base: this.data.groups[g].reminds[i].offset,
      offset: null,
      horizontal: null
    };
  },

  onTouchMove(e) {
    const s = this.swipe;
    if (!s) return;
    const touch = e.touches[0];
    const dx = touch.clientX - s.x;
    const dy = touch.clientY - s.y;
    if (s.horizontal === null) {
      if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
      s.horizontal = Math.abs(dx) > Math.abs(dy);
    }
    if (!s.horizontal) return;
    const offset = Math.max(-this.deleteWidth, Math.min(0, s.base + dx));
    if (offset !== s.offset) {
      s.offset = offset;
      this.setData({ ['groups[' + s.g + '].reminds[' + s.i + '].offset']: offset });
    }
  },

  onTouchEnd() {
    const s = this.swipe;
    this.swipe = null;
    if (!s || !s.horizontal || s.offset === null) return;
    const open = s.offset < -this.deleteWidth / 3;
    this.setData({ ['groups[' + s.g + '].reminds[' + s.i + '].offset']: open ? -this.deleteWidth : 0 });
    this.openKey = open ? s.key : null;
  },

  closeSwipe() {
    if (!this.openKey) return;
    const [g, i] = this.openKey.split('-');
    this.openKey = null;
    if (this.data.groups[g] && this.data.groups[g].reminds[i]) {
      this.setData({ ['groups[' + g + '].reminds[' + i + '].offset']: 0 });
    }
  },

  onScroll() {
    if (this.openKey && !this.swipe) this.closeSwipe();
  }
});
