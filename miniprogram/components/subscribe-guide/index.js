const api = require('../../utils/api');
const { officialAccount } = require('../../config');

Component({
  data: {
    accountName: officialAccount.name,
    canOpen: !!officialAccount.originalId && typeof wx.openOfficialAccountProfile === 'function',
    opening: false,
    checking: false,
    message: ''
  },

  lifetimes: {
    attached() {
      this.alive = true;
    },
    detached() {
      this.alive = false;
    }
  },

  pageLifetimes: {
    hide() {
      this.wasHidden = true;
    },
    show() {
      // Not on initial render. Returning from WeChat search or the account checks once,
      // including when this guide is on a shared reminder rather than the list page.
      if (!this.wasHidden) return;
      this.wasHidden = false;
      this.checkSubscription(false);
    }
  },

  methods: {
    tryDemo() {
      wx.navigateTo({ url: '/pages/demo/demo' });
    },

    openAccount() {
      if (this.data.opening) return;
      if (!this.data.canOpen) {
        this.copyName();
        return;
      }
      this.setData({ opening: true, message: '' });
      wx.openOfficialAccountProfile({
        username: officialAccount.originalId,
        fail: (err) => {
          if (!this.alive || /cancel/i.test(err.errMsg || '')) return;
          // Never copy without a click: let the user choose the fallback themselves.
          this.setData({ canOpen: false, message: '暂时无法直接打开，可复制名称到微信搜索。' });
        },
        complete: () => {
          if (this.alive) this.setData({ opening: false });
        }
      });
    },

    copyName() {
      wx.setClipboardData({
        data: officialAccount.name,
        success: () => {
          if (this.alive) this.setData({ message: '回到微信搜索并关注，返回这里即可继续。' });
        },
        fail: () => {
          if (this.alive) this.setData({ message: '未能复制，可在微信搜索「' + officialAccount.name + '」。' });
        }
      });
    },

    retry() {
      this.checkSubscription(true);
    },

    checkSubscription(manual) {
      if (this.data.checking) return;
      this.setData({ checking: true });
      api.checkSubscription()
        .then(() => {
          if (this.alive) this.triggerEvent('retry', { silent: true });
        })
        .catch((err) => {
          // Leaving without following is normal, not a reason to interrupt the user.
          if (!this.alive || !manual) return;
          this.setData({
            message: err.code === 'not_subscribed'
              ? '暂未确认关注。若已关注，可在公众号发条消息后再试。'
              : '暂时无法确认，请稍后再试。'
          });
        })
        .finally(() => {
          if (this.alive) this.setData({ checking: false });
        });
    }
  }
});
