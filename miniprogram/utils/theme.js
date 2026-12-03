// Colours for wxml attributes and native components, which can't read the CSS variables in app.wxss
const PALETTES = {
  // --bg and --positive of each appearance
  light: { background: '#ffffff', positive: '#387ef5' },
  dark: { background: '#121212', positive: '#5a97f8' }
};

function colors(theme = wx.getAppBaseInfo().theme) {
  return PALETTES[theme] || PALETTES.light;
}

// Calls back with the current colours right away, as a relaunched page may outlive a theme change,
// then on every change. Returns the function that stops listening.
function watch(callback) {
  const onChange = (res) => callback(colors(res.theme));
  callback(colors());
  wx.onThemeChange(onChange);
  return () => wx.offThemeChange(onChange);
}

module.exports = { colors, watch };
