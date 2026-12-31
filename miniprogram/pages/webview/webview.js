const { baseUrl } = require('../../config');

Page({
  data: {
    // Keep the source before the hash so Django can omit AdSense from the initial HTML.
    url: baseUrl + '/reminds/?from=miniprogram#/'
  }
});
