const api = require('../../utils/api');
const theme = require('../../utils/theme');
const fmt = require('../../utils/format');
const { nameOf } = require('../../utils/avatar');

const app = getApp();

const DEFER_DIRECTIONS = [
  { label: '准时', sign: 0 },
  { label: '提前', sign: -1 },
  { label: '延后', sign: 1 }
];
const DEFER_MODES = DEFER_DIRECTIONS.map((d) => d.label);
const DEFER_UNITS = fmt.DEFER_UNITS.map((u) => u.label);
const REPEAT_MODES = ['不重复', '每'];
const REPEAT_UNITS = Object.keys(fmt.REPEAT_NAMES);

const EDITABLE_FIELDS = ['title', 'time', 'defer', 'rule', 'desc'];

const COUNTS = Array.from({ length: 100 }, (_, i) => String(i + 1));

function repeatUnits(count) {
  return count > COUNTS.length ? ['hour'] : REPEAT_UNITS;
}

// Keep an existing large count selectable, e.g. a 120-hour interval.
function picker(modes, units, selection) {
  const { mode, count, unit } = selection || { mode: 0, count: 1, unit: 0 };
  const counts = count > COUNTS.length ? COUNTS.concat(String(count)) : COUNTS;
  return {
    range: [modes, counts, units],
    index: [mode, counts.indexOf(String(count)), unit]
  };
}

function pick(remind) {
  const r = {};
  EDITABLE_FIELDS.forEach((k) => { r[k] = remind[k]; });
  r.rule = Object.assign({}, remind.rule);
  r.desc = remind.desc || '';
  return r;
}

Page({
  data: {
    id: '',
    model: null,
    view: {},
    isOwner: false,
    canSubscribe: false,
    subscribing: false,
    modified: false,
    saving: false,
    leaving: false,
    notSubscribed: false,
    notFound: false,
    loadFailed: false,
    showParticipants: false,
    people: [],
    ownerName: '',
    deferPicker: null,
    repeatPicker: null,
    onTimeRange: [DEFER_MODES, [''], ['']],
    noRepeatRange: [REPEAT_MODES, [''], ['']],
    lunarRepeat: false
  },

  remind: null,
  original: null,
  loadSeq: 0,

  onLoad(options) {
    this.setData({ id: options.id });
    const cached = app.globalData.currentRemind;
    if (cached && cached.id === options.id) {
      this.setRemind(cached);
    }
    this.load();
  },

  load(event) {
    const silent = !!this.data.model || !!(event && event.detail && event.detail.silent);
    const seq = ++this.loadSeq;
    return api.get(this.data.id, { silent })
      .then((remind) => {
        // A write or a newer load happened meanwhile
        if (seq !== this.loadSeq) return;
        this.setData({ notSubscribed: false, notFound: false, loadFailed: false });
        // The cached remind is editable straight away, never throw away what was typed meanwhile
        if (!this.data.modified) this.setRemind(remind);
        this.askToSubscribe();
      })
      .catch((err) => {
        if (seq !== this.loadSeq) return;
        this.setData({
          notSubscribed: err.code === 'not_subscribed',
          notFound: err.statusCode === 404,
          loadFailed: !this.data.model && err.code !== 'not_subscribed' && err.statusCode !== 404
        });
      });
  },

  setRemind(remind, edits = {}) {
    const userID = app.userID();
    const isOwner = remind.owner.id === userID;
    const people = [remind.owner].concat(remind.participants || []);
    this.remind = remind;
    this.original = pick(remind);
    this.setData({
      model: Object.assign(pick(remind), edits),
      isOwner,
      canSubscribe: !!userID && !people.some((p) => p.id === userID),
      people: people.map((p) => ({
        id: p.id,
        nickname: p.nickname || '',
        name: nameOf(p, p.id === userID),
        avatar: fmt.avatar(p.headimgurl)
      })),
      ownerName: nameOf(remind.owner, isOwner, '好友')
    });
    this.refreshView();
  },

  refreshView() {
    const m = this.data.model;
    const defer = m.defer || 0;
    const unit = fmt.deferUnit(defer);
    const lunarRepeat = !!(m.rule && m.rule.kind === 'lunar');
    const repeat = fmt.getRepeat(m.rule);
    const units = repeatUnits(repeat && repeat.count);
    this.setData({
      view: {
        date: fmt.formatDate(m.time),
        time: fmt.formatTime(m.time),
        dateText: fmt.groupTitle(m.time),
        defer: fmt.formatDefer(defer),
        repeat: lunarRepeat ? (this.remind.repeat_text || fmt.formatRepeat(m.rule)) : fmt.formatRepeat(m.rule)
      },
      lunarRepeat,
      deferPicker: picker(DEFER_MODES, DEFER_UNITS, unit && {
        mode: DEFER_DIRECTIONS.findIndex((d) => d.sign === Math.sign(defer)),
        count: Math.abs(defer / unit.value),
        unit: fmt.DEFER_UNITS.indexOf(unit)
      }),
      repeatPicker: picker(REPEAT_MODES, units.map((key) => fmt.REPEAT_NAMES[key]), repeat && {
        mode: 1,
        count: repeat.count,
        unit: units.indexOf(repeat.key)
      }),
      modified: this.isModified()
    });
  },

  // Fields edited since loaded, only these are saved so that newer server values of the others are kept
  changes(original = this.original) {
    const m = this.data.model;
    const changes = {};
    EDITABLE_FIELDS.forEach((k) => {
      if (JSON.stringify(m[k]) !== JSON.stringify(original[k])) changes[k] = m[k];
    });
    return changes;
  },

  isModified() {
    return Object.keys(this.changes()).length > 0;
  },

  askToSubscribe() {
    if (!this.data.canSubscribe || this.data.subscribing) return;
    const remind = this.remind;
    wx.showModal({
      title: '是否订阅此提醒？',
      content: remind.title + (remind.desc ? '\n' + remind.desc : ''),
      confirmText: '订阅',
      confirmColor: theme.colors().positive,
      success: (res) => {
        if (!res.confirm || !this.data.canSubscribe || this.data.subscribing) return;
        this.setData({ subscribing: true });
        api.subscribe(remind.id).then((newRemind) => {
          // A pending reload may still list us as a visitor.
          this.loadSeq++;
          this.setRemind(newRemind);
          app.globalData.listDirty = true;
          wx.showToast({ title: '订阅成功' });
        }, () => {
          // The API shows the error. Leave the subscribe action available for retry.
        }).finally(() => this.setData({ subscribing: false }));
      }
    });
  },

  // Typing only changes whether there is something to save, the pickers stay as they are
  onTextInput(e) {
    this.setData({ ['model.' + e.currentTarget.dataset.field]: e.detail.value });
    this.setData({ modified: this.isModified() });
  },

  explainLunarRule() {
    wx.showToast({
      title: '请在公众号重新创建提醒，此项暂不支持修改',
      icon: 'none',
      duration: 5000
    });
  },

  onDateChange(e) {
    if (this.data.lunarRepeat) return;
    const [y, mo, d] = e.detail.value.split('-').map(Number);
    const t = new Date(this.data.model.time);
    t.setFullYear(y, mo - 1, d);
    this.setData({ 'model.time': t.getTime() });
    this.refreshView();
  },

  onTimeChange(e) {
    const [h, mi] = e.detail.value.split(':').map(Number);
    const t = new Date(this.data.model.time);
    t.setHours(h, mi, 0, 0);
    this.setData({ 'model.time': t.getTime() });
    this.refreshView();
  },

  // Only the picker moves until the user confirms. Cancel restores the model's selection.
  onColumnChange(e) {
    const { column, value } = e.detail;
    const { picker } = e.currentTarget.dataset;
    const changes = { [picker + '.index[' + column + ']']: value };
    if (picker === 'repeatPicker' && column === 1) {
      const { range } = this.data.repeatPicker;
      const units = repeatUnits(range[1][value]);
      if (units.length !== range[2].length) {
        changes['repeatPicker.range[2]'] = units.map((key) => fmt.REPEAT_NAMES[key]);
        changes['repeatPicker.index[2]'] = units.indexOf('hour');
      }
    }
    this.setData(changes);
  },

  onDeferChange(e) {
    const [mode, count, unit] = e.detail.value;
    const sign = DEFER_DIRECTIONS[mode].sign;
    const defer = sign ? sign * Number(this.data.deferPicker.range[1][count]) * fmt.DEFER_UNITS[unit].value : 0;
    this.setData({ 'model.defer': defer });
    this.refreshView();
  },

  onRepeatChange(e) {
    if (this.data.lunarRepeat) return;
    const [mode, count, unit] = e.detail.value;
    let rule = {};
    if (mode) {
      const every = Number(this.data.repeatPicker.range[1][count]);
      const key = repeatUnits(every)[unit];
      const original = this.original.rule;
      // Restoring the original selection must also restore its anchor and calendar date.
      rule = original.unit === key && original.every === every
        ? original
        : { kind: key === 'hour' ? 'interval' : 'solar', unit: key, every };
    }
    this.setData({ 'model.rule': rule });
    this.refreshView();
  },

  save() {
    if (this.data.saving) return;
    if (!this.data.modified) {
      wx.showToast({ title: '没有需要保存的修改', icon: 'none' });
      return;
    }
    const m = this.data.model;
    if (!m.title.trim()) {
      wx.showToast({ title: '请输入提醒内容', icon: 'none' });
      return;
    }
    this.setData({ saving: true });
    // Outdates loads still in flight
    this.loadSeq++;
    const submitted = pick(m);
    api.update(this.data.id, this.changes()).then((remind) => {
      app.globalData.listDirty = true;
      // Keeps what was typed while saving, everything else is what the server has now
      this.setRemind(remind, this.changes(submitted));
      wx.showToast(this.data.modified
        ? { title: '还有新修改未保存', icon: 'none' }
        : { title: '更新成功' });
    }, () => {
      // The API shows the error. Keep the draft for retry.
    }).finally(() => this.setData({ saving: false }));
  },

  remove() {
    api.confirmRemove(this.data.id, this.data.isOwner).then((removed) => {
      if (!removed) return;
      app.globalData.listDirty = true;
      this.setData({ leaving: true });
      setTimeout(() => this.goHome(), 800);
    });
  },

  onBack() {
    const { leaving, showParticipants } = this.data;
    if (leaving) return;
    const stay = () => this.setData({ leaving: false });
    // Remount the page-container if we stay, so the next back gesture is handled too.
    this.setData({ leaving: true, showParticipants: false }, () => {
      if (showParticipants || !this.data.modified || this.data.saving) {
        if (this.data.saving) wx.showToast({ title: '正在保存，请稍候', icon: 'none' });
        stay();
        return;
      }
      wx.showModal({
        title: '有修改尚未保存',
        content: '返回后将丢失未保存的修改。',
        cancelText: '继续编辑',
        confirmText: '放弃修改',
        confirmColor: '#ef473a',
        success: (res) => res.confirm ? this.goHome() : stay(),
        fail: stay
      });
    });
  },

  goHome() {
    const fail = () => this.setData({ leaving: false });
    if (getCurrentPages().length > 1) {
      wx.navigateBack({ fail });
    } else {
      wx.switchTab({ url: '/pages/list/list', fail });
    }
  },

  openParticipants() {
    if (this.data.people.length <= 1) {
      wx.showModal({
        title: '参与者',
        content: '目前还没有人订阅这条提醒，快点击下方“分享”，把它发给好友或群聊，让别的小伙伴也能收到这个提醒吧~',
        showCancel: false,
        confirmText: '好的'
      });
      return;
    }
    this.setData({ showParticipants: true });
  },

  closeParticipants() {
    this.setData({ showParticipants: false });
  },

  noop() {},

  onShareAppMessage() {
    const remind = this.remind;
    if (!remind) return {};
    return {
      title: '[微定时] ' + remind.title + ' ' + fmt.formatDate(remind.time) + ' ' + fmt.formatTime(remind.time),
      path: '/pages/detail/detail?id=' + remind.id
    };
  }
});
