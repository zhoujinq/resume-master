# v3.4.0 发布说明

v3.4.0 是**分发与上手层**的版本：封板前生产标准、唯一视觉标准（思源宋体＋思源黑体、#2F5BEA）与验收口径沿用 v3.3.0，不改动生产链与门禁语义。

## 变更

1. **品牌标识**：新增 `docs/assets/logo.svg`（蓝色印章＋文档核验图形），接入 `docs/index.html` 与 `docs/tutorial.html` 头部及 favicon。
2. **傻瓜式教程**：`docs/tutorial.html` 重写为一站式入口。顶部「一键下载」区提供：
   - 完整包 zip 直接下载（GitHub archive，无需 clone）；
   - Lite 单文件直接下载；
   - 在线微调样例（`editor.html`，零安装）；
   - 封板样例 DOCX／PDF／QA 报告直接下载或查看。
   普通用户路径不再要求 clone／pip；安装依赖与跑门禁的命令折叠到「工程师区」。
3. **README 一键下载**：新增「一键下载（不用 clone）」小节与 v3.4.0 变更小节。
4. **版本号**：活跃文件（SKILL.md、README.md、lite、docs/index.html、docs/editor.html、assets/editor-runtime.js、scripts/publish_qa.py）品牌版本 bump 至 v3.4.0；契约测试 `tests/test_v3_contract.py` 的版本断言同步更新。历史设计／需求文档保留 v3.3.0 命名以保留决策痕迹。

## 不变

- 唯一产物路线：事实 YAML → DOCX → Microsoft Word PDF。
- 证据台账、JD 差距映射、结构套话审计、改前改后对账、真实 QA、封板后微调的全部边界与门禁。
- 公开样例全部虚构；真实隐私不入库。

## 验收

- `python -m unittest discover -s tests -p "test_*.py"` 中契约族（单路线／固定视觉／网站链接与样例指标／隐私）保持通过。
- 预览页与教程页相对资源（含 logo.svg、tutorial.html）均存在，样例 PDF 字节指标不变。