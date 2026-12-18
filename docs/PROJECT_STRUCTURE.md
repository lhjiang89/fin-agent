# 项目目录说明

```text
fin-agent/
├── fin_agent/              # Agent、工具、检索和领域逻辑
├── scripts/                # 可运行的 CLI、数据准备和评测入口
├── tests/                  # 单元与集成测试
├── fixtures/               # 冻结行情、公告快照、PDF 与检索块
├── evals/                  # 评测题集、评分说明、运行结果和评测专用 fixture
│   ├── fixtures/
│   └── runs/
├── docs/                   # 项目与学习文档
│   ├── learning/           # 84 天计划和逐日学习记录
│   │   ├── day13/
│   │   └── day14/
│   └── interview/          # 面试练习题和复习材料
├── weekly_summaries/       # 按周归档的学习总结
├── runs/                   # Agent 真实运行轨迹（每次运行单独留档）
├── .state/                 # 本地 SQLite 会话状态（忽略，不提交）
├── output/                 # 对外展示素材，例如小红书图文
├── README.md               # 项目快速开始和运行方式
└── requirements.txt        # Python 依赖
```

## 文件归档约定

- 新增学习路线、逐日计划放在 `docs/learning/`；某天的长篇复盘放入对应 `dayNN/` 子目录。
- 面试题、参考答案和练习手册放在 `docs/interview/`。
- 周总结统一放在 `weekly_summaries/WEEK{周数}_OUTPUT.md`。
- 机器可读评测输入、结果和评测过程说明放在 `evals/`；原始行情/公告样本放在 `fixtures/`。
- 运行脚本只放在 `scripts/`，可复用业务实现只放在 `fin_agent/`。
- `.state/` 保存本机线程状态数据库，属于运行时私有数据，不提交；`runs/` 保存 Agent 运行时生成的 trace；`evals/runs/` 保存评测脚本产出的可复现结果，两者用途不同。
- `output/` 用于导出的展示成品，不存代码运行数据或学习记录。
