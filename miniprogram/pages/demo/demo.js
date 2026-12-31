const fmt = require('../../utils/format');

Page({
  data: {
    groups: [],
    example: null,
    notFound: false
  },

  onLoad(options) {
    wx.hideShareMenu();
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    tomorrow.setHours(9, 0, 0, 0);
    const examples = [
      {
        id: 'meeting', title: '开会', time: tomorrow.getTime(),
        defer: -10, rule: {}, desc: '讨论本周工作安排，提前准备会议资料。'
      },
      {
        id: 'shared-dinner', title: '好友聚餐', time: tomorrow.getTime() + 9 * 3600000,
        ownerName: '小林', defer: -30, rule: {}, desc: '小林分享的聚餐提醒：明天18点在老地方见。'
      },
      {
        id: 'reading', title: '每天阅读', time: tomorrow.getTime() + 12 * 3600000,
        defer: 0, rule: { kind: 'solar', unit: 'day', every: 1 }, desc: '每天留一点时间，读几页喜欢的书。'
      }
    ].map((item) => Object.assign({}, item, {
      timeText: fmt.formatTime(item.time),
      dateText: fmt.formatDate(item.time),
      deferText: fmt.formatDefer(item.defer),
      repeatText: fmt.formatRepeat(item.rule),
      repeats: !!fmt.getRepeat(item.rule)
    }));

    if (options.example) {
      const example = examples.find((item) => item.id === options.example);
      this.setData({ example: example || null, notFound: !example });
      wx.setNavigationBarTitle({ title: '示例详情' });
    } else {
      this.setData({ groups: fmt.groupByDate(examples) });
    }
  },

  viewDetail(e) {
    wx.navigateTo({ url: '/pages/demo/demo?example=' + e.currentTarget.dataset.id });
  }
});
