/* 全站手绘线性 SVG 图标库：默认线性描边，选中态（.on / .active / .filled）切换为填充。 */

const ICONS = {
  /* 品牌标志：华农麦穗幼芽 + 领航星标 */
  brand: {
    o: '<path d="M12 21V9.5"/>'
      + '<path d="M12 16.5C7.6 16.5 4.8 13.8 4.8 9.8C8.6 9.8 11.4 12.2 12 16.5Z"/>'
      + '<path d="M12 14C16.4 14 19.2 11.3 19.2 7.3C15.4 7.3 12.6 9.7 12 14Z"/>'
      + '<path d="M12 2.5L13.7 6L12 9.5L10.3 6Z"/>',
    f: '<path d="M12 21V9.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
      + '<path d="M12 17C7.2 17 4.2 14.1 4.2 9.5C8.5 9.5 11.5 12.1 12 17Z"/>'
      + '<path d="M12 14.5C16.8 14.5 19.8 11.6 19.8 7C15.5 7 12.5 9.6 12 14.5Z"/>'
      + '<path d="M12 2.2L14 6L12 9.8L10 6Z"/>',
  },

  /* 侧栏折叠按钮 */
  menu: {
    o: '<path d="M4 6.5h16M4 12h16M4 17.5h16"/>',
    f: '<rect x="3.5" y="5.3" width="17" height="2.4" rx="1.2"/>'
      + '<rect x="3.5" y="10.8" width="17" height="2.4" rx="1.2"/>'
      + '<rect x="3.5" y="16.3" width="17" height="2.4" rx="1.2"/>',
  },

  /* 主页对话 */
  chat: {
    o: '<path d="M4.5 6A2.5 2.5 0 0 1 7 3.5h10A2.5 2.5 0 0 1 19.5 6v8.5A2.5 2.5 0 0 1 17 17h-5.4l-3.9 3.2c-.5.4-1.2.05-1.2-.6V17H7a2.5 2.5 0 0 1-2.5-2.5V6Z"/>'
      + '<path d="M8.5 8.8h7M8.5 12.2h4.5"/>',
    f: '<path fill-rule="evenodd" d="M3.8 6A3.2 3.2 0 0 1 7 2.8h10A3.2 3.2 0 0 1 20.2 6v8.5A3.2 3.2 0 0 1 17 17.7h-5.1l-3.8 3.1c-.9.7-2.2.1-2.2-1v-2.1H7A3.2 3.2 0 0 1 3.8 14.5V6Z'
      + 'M8.2 8.75a.85.85 0 0 1 .85-.85h5.9a.85.85 0 1 1 0 1.7h-5.9a.85.85 0 0 1-.85-.85Z'
      + 'M8.2 12.25a.85.85 0 0 1 .85-.85h3.5a.85.85 0 1 1 0 1.7h-3.5a.85.85 0 0 1-.85-.85Z"/>',
  },

  /* 新对话（圆角气泡 + 加号，与全站线性图标风格一致） */
  newChat: {
    o: '<path d="M4.5 6A2.5 2.5 0 0 1 7 3.5h10A2.5 2.5 0 0 1 19.5 6v8.5A2.5 2.5 0 0 1 17 17h-5.4l-3.9 3.2c-.5.4-1.2.05-1.2-.6V17H7a2.5 2.5 0 0 1-2.5-2.5V6Z"/>'
      + '<path d="M12 7.4v5.7M9.15 10.25h5.7"/>',
    f: '<path fill-rule="evenodd" d="M3.8 6A3.2 3.2 0 0 1 7 2.8h10A3.2 3.2 0 0 1 20.2 6v8.5A3.2 3.2 0 0 1 17 17.7h-5.1l-3.8 3.1c-.9.7-2.2.1-2.2-1v-2.1H7A3.2 3.2 0 0 1 3.8 14.5V6Z'
      + 'M12 6.8a.85.85 0 0 1 .85.85v1.75h1.75a.85.85 0 1 1 0 1.7h-1.75v1.75a.85.85 0 1 1-1.7 0V11.1H9.4a.85.85 0 1 1 0-1.7h1.75V7.65A.85.85 0 0 1 12 6.8Z"/>',
  },

  /* 绩点计算器 */
  calc: {
    o: '<rect x="3.5" y="3.5" width="17" height="17" rx="3"/>'
      + '<path d="M8 16.5v-4M12 16.5V7.5M16 16.5v-6"/>',
    f: '<path fill-rule="evenodd" d="M6.5 2.8h11A3.7 3.7 0 0 1 21.2 6.5v11a3.7 3.7 0 0 1-3.7 3.7h-11a3.7 3.7 0 0 1-3.7-3.7v-11A3.7 3.7 0 0 1 6.5 2.8Z'
      + 'M8 11.5a.9.9 0 0 1 .9.9v3.9a.9.9 0 1 1-1.8 0v-3.9a.9.9 0 0 1 .9-.9Z'
      + 'M12 6.8a.9.9 0 0 1 .9.9v8.6a.9.9 0 1 1-1.8 0V7.7a.9.9 0 0 1 .9-.9Z'
      + 'M16 9.5a.9.9 0 0 1 .9.9v5.9a.9.9 0 1 1-1.8 0v-5.9a.9.9 0 0 1 .9-.9Z"/>',
  },

  /* 我的成绩 */
  scores: {
    o: '<rect x="5" y="3" width="14" height="18" rx="2.5"/>'
      + '<path d="M8.5 8h7M8.5 12h7M8.5 16h4.2"/>',
    f: '<path fill-rule="evenodd" d="M7.5 2.3h9A3.2 3.2 0 0 1 19.7 5.5v13a3.2 3.2 0 0 1-3.2 3.2h-9a3.2 3.2 0 0 1-3.2-3.2v-13A3.2 3.2 0 0 1 7.5 2.3Z'
      + 'M8.2 8a.85.85 0 0 1 .85-.85h5.9a.85.85 0 1 1 0 1.7h-5.9A.85.85 0 0 1 8.2 8Z'
      + 'M8.2 12a.85.85 0 0 1 .85-.85h5.9a.85.85 0 1 1 0 1.7h-5.9A.85.85 0 0 1 8.2 12Z'
      + 'M8.2 16a.85.85 0 0 1 .85-.85h3.4a.85.85 0 1 1 0 1.7h-3.4A.85.85 0 0 1 8.2 16Z"/>',
  },

  /* 门槛对照 */
  goals: {
    o: '<circle cx="12" cy="12" r="8.8"/>'
      + '<circle cx="12" cy="12" r="5"/>'
      + '<circle cx="12" cy="12" r="1.5"/>',
    f: '<path fill-rule="evenodd" d="M12 2.6a9.4 9.4 0 1 0 0 18.8 9.4 9.4 0 0 0 0-18.8Z'
      + 'M12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12Z'
      + 'M12 8.4a3.6 3.6 0 1 0 0 7.2 3.6 3.6 0 0 0 0-7.2Z"/>',
  },

  /* 活动篮 */
  basket: {
    o: '<path d="M8.2 9.5l3-5.2M15.8 9.5l-3-5.2M3.5 9.5h17"/>'
      + '<path d="M5.2 9.5l1.2 8.2a2.2 2.2 0 0 0 2.2 1.8h6.8a2.2 2.2 0 0 0 2.2-1.8l1.2-8.2"/>'
      + '<path d="M9.8 13v3.5M14.2 13v3.5"/>',
    f: '<path d="M8.2 9.5l3-5.2M15.8 9.5l-3-5.2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
      + '<rect x="3" y="8.5" width="18" height="2.4" rx="1.2"/>'
      + '<path fill-rule="evenodd" d="M5 10.5h14l-1.1 7.6a2.6 2.6 0 0 1-2.6 2.2H8.7a2.6 2.6 0 0 1-2.6-2.2L5 10.5Z'
      + 'M9.8 12.7a.85.85 0 0 1 .85.85v3.4a.85.85 0 1 1-1.7 0v-3.4a.85.85 0 0 1 .85-.85Z'
      + 'M14.2 12.7a.85.85 0 0 1 .85.85v3.4a.85.85 0 1 1-1.7 0v-3.4a.85.85 0 0 1 .85-.85Z"/>',
  },

  /* 计算口径 */
  rules: {
    o: '<path d="M12 6.5c-2-1.5-4.7-2.2-8-1.9v12.8c3.3-.3 6 .4 8 1.9 2-1.5 4.7-2.2 8-1.9V4.6c-3.3-.3-6 .4-8 1.9Z"/>'
      + '<path d="M12 6.5v12.8"/>',
    f: '<path d="M11.1 5.9C9.1 4.5 6.4 3.8 3.2 4.1v13.4c3.2-.3 5.9.4 7.9 1.8V5.9Z"/>'
      + '<path d="M12.9 5.9c2-1.4 4.7-2.1 7.9-1.8v13.4c-3.2-.3-5.9.4-7.9 1.8V5.9Z"/>',
  },

  /* 设置 */
  settings: {
    o: '<circle cx="12" cy="12" r="3"/>'
      + '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 .92-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 .92 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51.92H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51.92Z"/>',
    f: '<path fill-rule="evenodd" d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 .92-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 .92 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51.92H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51.92Z'
      + 'M12 8.7a3.3 3.3 0 1 0 0 6.6 3.3 3.3 0 0 0 0-6.6Z"/>',
  },

  /* 数据口径说明（三角尺） */
  docs: {
    o: '<path d="M4 20h16L4 4v16Z"/>'
      + '<path d="M7.8 16.2h5.4L7.8 10.8v5.4Z"/>'
      + '<path d="M4 9.5h2M4 13h1.6M4 16.5h2"/>',
    f: '<path fill-rule="evenodd" d="M3.3 20.7h17.4L3.3 3.3v17.4Z'
      + 'M7.5 16.5h6L7.5 10.5v6Z"/>',
  },

  /* 指南针（竞赛与发展路线） */
  compass: {
    o: '<circle cx="12" cy="12" r="9"/>'
      + '<path d="M15.8 8.2l-2.3 5.3-5.3 2.3 2.3-5.3 5.3-2.3Z"/>',
    f: '<path fill-rule="evenodd" d="M12 2.4a9.6 9.6 0 1 0 0 19.2 9.6 9.6 0 0 0 0-19.2Z'
      + 'M16.2 7.8l-2.6 5.8-5.8 2.6 2.6-5.8 5.8-2.6Z"/>'
      + '<circle cx="12" cy="12" r="1.2"/>',
  },

  /* 学位帽（保研） */
  gradCap: {
    o: '<path d="M2.5 9.5L12 5l9.5 4.5L12 14 2.5 9.5Z"/>'
      + '<path d="M6 11.5v4.5c0 1.6 2.7 3 6 3s6-1.4 6-3v-4.5"/>'
      + '<path d="M20.5 10v5.5"/>',
    f: '<path d="M1.8 9.5L12 4.6l10.2 4.9L12 14.4 1.8 9.5Z"/>'
      + '<path d="M5.6 12.6L12 15.7l6.4-3.1v3.6c0 1.8-2.9 3.3-6.4 3.3s-6.4-1.5-6.4-3.3v-3.6Z"/>'
      + '<path d="M20.5 9.8v6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>',
  },

  /* 实验烧瓶（生化大赛） */
  flask: {
    o: '<path d="M9 3h6"/>'
      + '<path d="M10 3v5.5L5.2 17.6A2.2 2.2 0 0 0 7.1 21h9.8a2.2 2.2 0 0 0 1.9-3.4L14 8.5V3"/>'
      + '<path d="M7.6 15h8.8"/>',
    f: '<path d="M9 3h6M10 3v5.5L5.2 17.6A2.2 2.2 0 0 0 7.1 21h9.8a2.2 2.2 0 0 0 1.9-3.4L14 8.5V3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
      + '<path d="M7.6 14.5h8.8l2 3.3A1.7 1.7 0 0 1 16.9 20.5H7.1a1.7 1.7 0 0 1-1.5-2.7l2-3.3Z"/>',
  },

  /* 灯泡（大创申报） */
  bulb: {
    o: '<path d="M9 18h6M10 21h4"/>'
      + '<path d="M12 3a6 6 0 0 0-3.7 10.7c.7.6 1.2 1.4 1.4 2.3h4.6c.2-.9.7-1.7 1.4-2.3A6 6 0 0 0 12 3Z"/>',
    f: '<path d="M12 2.5a6.5 6.5 0 0 0-4 11.6c.7.5 1.1 1.2 1.3 2.1h5.4c.2-.9.6-1.6 1.3-2.1A6.5 6.5 0 0 0 12 2.5Z"/>'
      + '<rect x="8.8" y="17.6" width="6.4" height="1.7" rx=".85"/>'
      + '<rect x="9.8" y="20.2" width="4.4" height="1.7" rx=".85"/>',
  },

  /* 发送 / 停止 */
  send: {
    o: '<path d="M20.5 3.5L10 14"/>'
      + '<path d="M20.5 3.5L14 20.5l-3.6-7-7-3.6L20.5 3.5Z"/>',
    f: '<path d="M21.2 2.8L14.2 21.2l-3.8-7.4-7.4-3.8L21.2 2.8Z"/>',
  },
  stop: {
    o: '<rect x="6" y="6" width="12" height="12" rx="2.5"/>',
    f: '<rect x="5.5" y="5.5" width="13" height="13" rx="2.5"/>',
  },

  /* 链接（引用来源） */
  link: {
    o: '<path d="M10 13.5a4.5 4.5 0 0 0 6.4 0l2.2-2.2a4.5 4.5 0 0 0-6.4-6.4L10.8 6.3"/>'
      + '<path d="M14 10.5a4.5 4.5 0 0 0-6.4 0l-2.2 2.2a4.5 4.5 0 0 0 6.4 6.4l1.4-1.4"/>',
    f: '<path d="M10 13.5a4.5 4.5 0 0 0 6.4 0l2.2-2.2a4.5 4.5 0 0 0-6.4-6.4L10.8 6.3M14 10.5a4.5 4.5 0 0 0-6.4 0l-2.2 2.2a4.5 4.5 0 0 0 6.4 6.4l1.4-1.4" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
  },

  /* 折叠箭头 */
  chevronLeft: {
    o: '<path d="M14.5 6.5L9 12l5.5 5.5"/>',
    f: '<path d="M15.2 5.8L8.4 12l6.8 6.2V5.8Z"/>',
  },

  /* 外链箭头 */
  external: {
    o: '<path d="M7.5 16.5L16.5 7.5M9.5 7.5h7v7"/>',
    f: '<path d="M7.5 16.5L16.5 7.5M9.5 7.5h7v7" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>',
  },

  /* 刷新联网 */
  refresh: {
    o: '<path d="M20 11a8 8 0 0 0-14.5-4.4L4 8.2"/>'
      + '<path d="M4 4v4.2h4.2"/>'
      + '<path d="M4 13a8 8 0 0 0 14.5 4.4L20 15.8"/>'
      + '<path d="M20 20v-4.2h-4.2"/>',
    f: '<path d="M20 11a8 8 0 0 0-14.5-4.4L4 8.2M4 4v4.2h4.2M4 13a8 8 0 0 0 14.5 4.4L20 15.8M20 20v-4.2h-4.2" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>',
  },

  /* 卡片组 */
  cards: {
    o: '<path d="M12 3L3 8l9 5 9-5-9-5Z"/>'
      + '<path d="M3 12.5l9 5 9-5"/>'
      + '<path d="M3 17l9 5 9-5"/>',
    f: '<path d="M12 2.6L2.6 7.8 12 13l9.4-5.2L12 2.6Z"/>'
      + '<path d="M3 12.5l9 5 9-5M3 17l9 5 9-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
  },

  /* 附件文件图标：PDF / Word / 表格 / 幻灯片 / 压缩包 / 通用回形针 */
  filePdf: {
    o: '<path d="M6 3.5h7.5L18.5 8.5v12a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 20.5V5A1.5 1.5 0 0 1 6 3.5Z"/>'
      + '<path d="M13.5 3.5V8.5h5"/>'
      + '<path d="M8.5 13.5h5M8.5 17h3"/>',
    f: '<path fill-rule="evenodd" d="M6 2.8h7.7l5.5 5.5v12.2a2.2 2.2 0 0 1-2.2 2.2H6a2.2 2.2 0 0 1-2.2-2.2V5A2.2 2.2 0 0 1 6 2.8Z'
      + 'M13.2 4.2v4.6h4.6l-4.6-4.6Z'
      + 'M8.2 13.5a.8.8 0 0 1 .8-.8h5a.8.8 0 1 1 0 1.6H9a.8.8 0 0 1-.8-.8Z'
      + 'M8.2 17a.8.8 0 0 1 .8-.8h3a.8.8 0 1 1 0 1.6H9a.8.8 0 0 1-.8-.8Z"/>',
  },
  fileDoc: {
    o: '<path d="M6 3.5h7.5L18.5 8.5v12a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 20.5V5A1.5 1.5 0 0 1 6 3.5Z"/>'
      + '<path d="M13.5 3.5V8.5h5"/>'
      + '<path d="M8 12.5h8M8 16h8M8 19.2h4.5"/>',
    f: '<path fill-rule="evenodd" d="M6 2.8h7.7l5.5 5.5v12.2a2.2 2.2 0 0 1-2.2 2.2H6a2.2 2.2 0 0 1-2.2-2.2V5A2.2 2.2 0 0 1 6 2.8Z'
      + 'M13.2 4.2v4.6h4.6l-4.6-4.6Z'
      + 'M7.8 12.5a.8.8 0 0 1 .8-.8h6.8a.8.8 0 1 1 0 1.6H8.6a.8.8 0 0 1-.8-.8Z'
      + 'M7.8 16a.8.8 0 0 1 .8-.8h6.8a.8.8 0 1 1 0 1.6H8.6a.8.8 0 0 1-.8-.8Z"/>',
  },
  fileSheet: {
    o: '<rect x="4" y="3.5" width="16" height="17" rx="2"/>'
      + '<path d="M4 9h16M4 14.5h16M10 9v11.5"/>',
    f: '<path fill-rule="evenodd" d="M6 2.8h12A2.7 2.7 0 0 1 20.7 5.5v13a2.7 2.7 0 0 1-2.7 2.7H6a2.7 2.7 0 0 1-2.7-2.7v-13A2.7 2.7 0 0 1 6 2.8Z'
      + 'M5.5 9.2h4v4.5h-4V9.2ZM11 9.2h7.5v4.5H11V9.2ZM5.5 15.2h4v4h-4v-4ZM11 15.2h7.5v4H11v-4Z"/>',
  },
  fileSlide: {
    o: '<rect x="3.5" y="4.5" width="17" height="12" rx="2"/>'
      + '<path d="M12 16.5V20M8.5 20h7M8.5 12.5v-3M12 12.5V8.5M15.5 12.5v-2"/>',
    f: '<path fill-rule="evenodd" d="M5.5 3.8h13A2.7 2.7 0 0 1 21.2 6.5v8a2.7 2.7 0 0 1-2.7 2.7h-13a2.7 2.7 0 0 1-2.7-2.7v-8A2.7 2.7 0 0 1 5.5 3.8Z'
      + 'M8.5 9a.8.8 0 0 1 .8.8v3a.8.8 0 1 1-1.6 0v-3A.8.8 0 0 1 8.5 9Z'
      + 'M12 7.8a.8.8 0 0 1 .8.8v4.2a.8.8 0 1 1-1.6 0V8.6a.8.8 0 0 1 .8-.8Z'
      + 'M15.5 10a.8.8 0 0 1 .8.8v2a.8.8 0 1 1-1.6 0v-2a.8.8 0 0 1 .8-.8Z"/>'
      + '<path d="M12 17.2V20.5M8.5 20.5h7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  },
  fileZip: {
    o: '<rect x="4" y="4" width="16" height="16" rx="2.5"/>'
      + '<path d="M12 4v16M10 7.5h2M12 10.5h2M10 13.5h2M12 16.5h2"/>',
    f: '<path fill-rule="evenodd" d="M6.5 3.3h11A3.2 3.2 0 0 1 20.7 6.5v11a3.2 3.2 0 0 1-3.2 3.2h-11a3.2 3.2 0 0 1-3.2-3.2v-11A3.2 3.2 0 0 1 6.5 3.3Z'
      + 'M10.5 6.5h3v2h-3v-2ZM10.5 10.5h3v2h-3v-2ZM10.5 14.5h3v2h-3v-2Z"/>',
  },
  paperclip: {
    o: '<path d="M18.5 11.2l-7.2 7.2a4.5 4.5 0 0 1-6.4-6.4l7.9-7.9a3 3 0 0 1 4.2 4.2l-7.5 7.5a1.5 1.5 0 0 1-2.1-2.1l6.8-6.8"/>',
    f: '<path d="M18.5 11.2l-7.2 7.2a4.5 4.5 0 0 1-6.4-6.4l7.9-7.9a3 3 0 0 1 4.2 4.2l-7.5 7.5a1.5 1.5 0 0 1-2.1-2.1l6.8-6.8" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/>',
  },

  /* 下载 / 本地文件夹 */
  download: {
    o: '<path d="M12 4v10.5m0 0l-4-4m4 4l4-4"/>'
      + '<path d="M4.5 16.5V19a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-2.5"/>',
    f: '<path d="M12 3.8v10.5m0 0l-4-4m4 4l4-4M4.5 16.5V19a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-2.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  folder: {
    o: '<path d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.8a2 2 0 0 1 1.5.7l1.2 1.3h6.1A2.2 2.2 0 0 1 20.5 9.2v8.1a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2V7.2Z"/>',
    f: '<path d="M2.8 7.2A2.9 2.9 0 0 1 5.7 4.3h3.9a2.7 2.7 0 0 1 2 .9l1 1.1h5.7a2.9 2.9 0 0 1 2.9 2.9v8.1a2.9 2.9 0 0 1-2.9 2.9H5.7a2.9 2.9 0 0 1-2.9-2.9V7.2Z"/>',
  },

  /* 时间：闹钟（截止） / 日历（普通时间） */
  alarm: {
    o: '<circle cx="12" cy="13" r="7.5"/>'
      + '<path d="M12 9.2V13l2.6 1.8"/>'
      + '<path d="M5.5 4.2L3 6.8M18.5 4.2L21 6.8"/>',
    f: '<path d="M5.5 4.2L3 6.8M18.5 4.2L21 6.8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>'
      + '<path fill-rule="evenodd" d="M12 4.8a8.2 8.2 0 1 0 0 16.4 8.2 8.2 0 0 0 0-16.4Z'
      + 'M12 8.4a.9.9 0 0 1 .9.9v3.2l2.2 1.5a.9.9 0 1 1-1 1.5l-2.6-1.8a.9.9 0 0 1-.4-.75V9.3a.9.9 0 0 1 .9-.9Z"/>',
  },
  calendar: {
    o: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/>'
      + '<path d="M3.5 10h17M8 3v4M16 3v4"/>'
      + '<circle cx="8.5" cy="14" r=".9" fill="currentColor" stroke="none"/>'
      + '<circle cx="12" cy="14" r=".9" fill="currentColor" stroke="none"/>'
      + '<circle cx="15.5" cy="14" r=".9" fill="currentColor" stroke="none"/>',
    f: '<path d="M8 2.8v4M16 2.8v4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>'
      + '<path fill-rule="evenodd" d="M6 4.3h12A3.2 3.2 0 0 1 21.2 7.5v10.5a3.2 3.2 0 0 1-3.2 3.2H6a3.2 3.2 0 0 1-3.2-3.2V7.5A3.2 3.2 0 0 1 6 4.3Z'
      + 'M4.8 10.5v7.2A1.5 1.5 0 0 0 6.3 19.2h11.4a1.5 1.5 0 0 0 1.5-1.5v-7.2H4.8Z"/>'
      + '<circle cx="8.5" cy="14.5" r="1.1"/><circle cx="12" cy="14.5" r="1.1"/><circle cx="15.5" cy="14.5" r="1.1"/>',
  },

  /* 设置页签：模型（芯片）/ 附件与 OCR（图像框）/ 账号与登录（安全锁） */
  cpu: {
    o: '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>'
      + '<rect x="9.5" y="9.5" width="5" height="5" rx=".8"/>'
      + '<path d="M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21"/>',
    f: '<path d="M9.5 2.8v3.7M14.5 2.8v3.7M9.5 17.5v3.7M14.5 17.5v3.7M2.8 9.5h3.7M2.8 14.5h3.7M17.5 9.5h3.7M17.5 14.5h3.7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
      + '<path fill-rule="evenodd" d="M8.2 5.8h7.6A2.4 2.4 0 0 1 18.2 8.2v7.6a2.4 2.4 0 0 1-2.4 2.4H8.2a2.4 2.4 0 0 1-2.4-2.4V8.2a2.4 2.4 0 0 1 2.4-2.4Z'
      + 'M9.8 9.2h4.4a.6.6 0 0 1 .6.6v4.4a.6.6 0 0 1-.6.6H9.8a.6.6 0 0 1-.6-.6V9.8a.6.6 0 0 1 .6-.6Z"/>',
  },
  imageScan: {
    o: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/>'
      + '<circle cx="8.8" cy="9.5" r="1.4"/>'
      + '<path d="M20.5 15.5l-4.5-4.5-5.5 5.5-2.3-2.3-4.7 4.7"/>',
    f: '<path fill-rule="evenodd" d="M6 3.8h12A3.2 3.2 0 0 1 21.2 7v10a3.2 3.2 0 0 1-3.2 3.2H6A3.2 3.2 0 0 1 2.8 17V7A3.2 3.2 0 0 1 6 3.8Z'
      + 'M8.8 7.6a1.7 1.7 0 1 0 0 3.4 1.7 1.7 0 0 0 0-3.4Z'
      + 'M19.2 16.4l-3.7-3.8a1 1 0 0 0-1.4 0l-3.6 3.6-1.7-1.7a1 1 0 0 0-1.4 0l-2.6 2.6v1a.8.8 0 0 0 .8.8h12.8a.8.8 0 0 0 .8-.8v-1.7Z"/>',
  },
  shieldLock: {
    o: '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/>'
      + '<path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>'
      + '<path d="M12 14.3v2.4"/>',
    f: '<path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"/>'
      + '<path fill-rule="evenodd" d="M7.5 9.8h9A3.2 3.2 0 0 1 19.7 13v5a3.2 3.2 0 0 1-3.2 3.2h-9A3.2 3.2 0 0 1 4.3 18v-5a3.2 3.2 0 0 1 3.2-3.2Z'
      + 'M12 13a1.5 1.5 0 0 0-.8 2.75v1.65a.8.8 0 1 0 1.6 0v-1.65A1.5 1.5 0 0 0 12 13Z"/>',
  },

  /* 状态与操作：成功 / 失败 / 警告 / 未知 / 勾 / 加 / 减 / 关闭 / 搜索 / 编辑 / 切换 / 箭头 */
  checkCircle: {
    o: '<circle cx="12" cy="12" r="9"/>'
      + '<path d="M8.5 12.3l2.3 2.3 4.8-5"/>',
    f: '<path fill-rule="evenodd" d="M12 2.4a9.6 9.6 0 1 0 0 19.2 9.6 9.6 0 0 0 0-19.2Z'
      + 'M16.2 9.2a.9.9 0 0 0-1.3-1.2l-4.1 4.3-1.7-1.7a.9.9 0 1 0-1.3 1.3l2.4 2.4a.9.9 0 0 0 1.3 0l4.7-5.1Z"/>',
  },
  xCircle: {
    o: '<circle cx="12" cy="12" r="9"/>'
      + '<path d="M9 9l6 6M15 9l-6 6"/>',
    f: '<path fill-rule="evenodd" d="M12 2.4a9.6 9.6 0 1 0 0 19.2 9.6 9.6 0 0 0 0-19.2Z'
      + 'M9.2 8a.9.9 0 0 0-1.2 1.2l2.8 2.8-2.8 2.8A.9.9 0 1 0 9.2 16l2.8-2.8 2.8 2.8a.9.9 0 1 0 1.2-1.2L13.2 12l2.8-2.8A.9.9 0 1 0 14.8 8L12 10.8 9.2 8Z"/>',
  },
  alertTriangle: {
    o: '<path d="M10.4 4.3L3.1 17a1.8 1.8 0 0 0 1.6 2.7h14.6a1.8 1.8 0 0 0 1.6-2.7L13.6 4.3a1.8 1.8 0 0 0-3.2 0Z"/>'
      + '<path d="M12 9.5v4"/>'
      + '<circle cx="12" cy="16.5" r=".8" fill="currentColor" stroke="none"/>',
    f: '<path fill-rule="evenodd" d="M9.9 3.9L2.5 16.8a2.3 2.3 0 0 0 2 3.5h15a2.3 2.3 0 0 0 2-3.5L14.1 3.9a2.4 2.4 0 0 0-4.2 0Z'
      + 'M12 8.7a.9.9 0 0 1 .9.9v3.7a.9.9 0 1 1-1.8 0V9.6a.9.9 0 0 1 .9-.9Z'
      + 'M12 15.6a1.1 1.1 0 1 0 0 2.2 1.1 1.1 0 0 0 0-2.2Z"/>',
  },
  helpCircle: {
    o: '<circle cx="12" cy="12" r="9"/>'
      + '<path d="M9.5 9.2a2.6 2.6 0 0 1 4.9.9c0 1.6-2.4 2.1-2.4 3.4"/>'
      + '<circle cx="12" cy="16.6" r=".8" fill="currentColor" stroke="none"/>',
    f: '<path fill-rule="evenodd" d="M12 2.4a9.6 9.6 0 1 0 0 19.2 9.6 9.6 0 0 0 0-19.2Z'
      + 'M12 6.8a3.3 3.3 0 0 0-3.3 2.7.9.9 0 1 0 1.8.3 1.5 1.5 0 0 1 3 .4c0 .8-.7 1.2-1.4 1.6-.6.4-1.1 1-1.1 2a.9.9 0 1 0 1.8 0c0-.3.2-.5.7-.9.8-.5 1.8-1.3 1.8-2.8A3.3 3.3 0 0 0 12 6.8Z'
      + 'M12 15.6a1.1 1.1 0 1 0 0 2.2 1.1 1.1 0 0 0 0-2.2Z"/>',
  },
  check: {
    o: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    f: '<path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  plus: {
    o: '<path d="M12 5v14M5 12h14"/>',
    f: '<path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
  },
  minus: {
    o: '<path d="M5 12h14"/>',
    f: '<path d="M5 12h14" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
  },
  close: {
    o: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    f: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
  },
  search: {
    o: '<circle cx="10.8" cy="10.8" r="6.5"/>'
      + '<path d="M15.8 15.8L20.5 20.5"/>',
    f: '<path d="M15.8 15.8L20.5 20.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>'
      + '<path fill-rule="evenodd" d="M10.8 3.6a7.2 7.2 0 1 0 0 14.4 7.2 7.2 0 0 0 0-14.4Z'
      + 'M10.8 7a3.8 3.8 0 1 0 0 7.6 3.8 3.8 0 0 0 0-7.6Z"/>',
  },
  edit: {
    o: '<path d="M15.5 4.5l4 4L9 19H5v-4L15.5 4.5Z"/>'
      + '<path d="M13 7l4 4"/>',
    f: '<path d="M15.5 4L20 8.5 9.2 19.3H4.7v-4.5L15.5 4Z"/>',
  },
  swap: {
    o: '<path d="M4.5 9h15m0 0l-3.5-3.5M19.5 9L16 12.5"/>'
      + '<path d="M19.5 15h-15m0 0L8 11.5M4.5 15L8 18.5"/>',
    f: '<path d="M4.5 9h15m0 0l-3.5-3.5M19.5 9L16 12.5M19.5 15h-15m0 0L8 11.5M4.5 15L8 18.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  arrowRight: {
    o: '<path d="M5 12h14m0 0l-4.5-4.5M19 12l-4.5 4.5"/>',
    f: '<path d="M5 12h14m0 0l-4.5-4.5M19 12l-4.5 4.5" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>',
  },
};

/** 生成手绘 SVG 图标 HTML。默认线性描边；父级带 .on/.active 或 opts.filled=true 时切换为填充。 */
export function icon(name, opts) {
  const def = ICONS[name];
  if (!def) return '';
  const o = opts || {};
  const cls = ['svg-ic', o.cls || '', o.filled ? 'filled' : ''].filter(Boolean).join(' ');
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">`
    + `<g class="ic-o" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${def.o}</g>`
    + `<g class="ic-f" fill="currentColor" stroke="none">${def.f || def.o}</g>`
    + `</svg>`;
}

/** 扫描并注入所有 [data-icon] 占位节点。 */
export function hydrateIcons(root) {
  const scope = root || document;
  scope.querySelectorAll('[data-icon]').forEach(el => {
    const name = el.dataset.icon;
    const filled = el.dataset.filled === '1';
    const cls = el.dataset.iconClass || '';
    const html = icon(name, { filled, cls });
    if (html) el.innerHTML = html;
  });
}

export const ICON_NAMES = Object.keys(ICONS);
