window.__ModuleLoader__.load({
  id: `@local/llm-research-orchestration`,
  factory: require => {
    const { jsx } = require('react/jsx-runtime')
    const inject = ['slots', 'sidebarRightTabs', 'sidebarRight']
    function DashboardPanel() {
      return jsx('iframe', {
        src: '/llm-research/dashboard.html',
        title: '科研看板',
        style: { border: '0', width: '100%', height: '100%', minHeight: '420px', background: 'transparent' },
      })
    }
    function apply(ctx) {
      ctx.effect(() => ctx.sidebarRightTabs.register({
        id: '@local/llm-research-orchestration/dashboard',
        kind: 'research-dashboard',
        priority: 'extension',
        title: () => '科研看板',
        guide: [{ id: 'research-dashboard', title: () => '科研看板', description: () => '四阶段 / 预计算 / 审计 / 异常只读快照', order: 20 }],
      }), 'llm-research: dashboard tab type')
      ctx.effect(() => ctx.slots.inject('sidebar.right.pane.tab', () => ctx.slots.register({
        name: 'sidebar.right.pane.tab',
        key: '@local/llm-research-orchestration/dashboard',
      }, DashboardPanel)), 'llm-research: dashboard tab body')
    }
    const module = { exports: {} }
    module.exports.apply = apply
    module.exports.inject = inject
    return module.exports
  },
})
