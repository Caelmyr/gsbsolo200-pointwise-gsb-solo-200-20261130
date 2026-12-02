# NotchFolio · 双轴尺 Section pair 协议实现与验证记录

任务分支：`gsb_solo_200_20`（装订钻模搬机位复核：横/竖毫米像素尺不同，各 1–2 mm/px）。

本目录是**验证工件与合成夹具**；产品代码在 `notchfolio/` 与 `static/`。
真实工单的原图与点读数据不在初始快照中（容器内无任何照片/工单数据文件），
因此真实订单的具体夹尺对未被臆造；已在持久库中建立 `awaiting_original_observations`
intake 工单，待原图与点读齐备后由引擎产出唯一选择并 Save finding。

## 新增能力（对既有功能纯增量，普通标定/距离量测回归通过）

- `notchfolio/dual_scale.py` — 纯数学决策引擎：
  - 斜尺约束 `L ∈ [lo,hi]`：`sqrt((dx·sx)²+(dy·sy)²)`，所有采用尺共用同一对 `(sx,sy)`；
  - 在 `(u,v)=(sx²,sy²)` 平面把每条尺变成两个线性半平面，与 `[1,2]²` 求凸多边形，
    **精确保留全部可行换算对**（多边形顶点 + 采样对 + 边缘极值；不把两轴范围当独立组合）；
  - 矛盾检测：单尺/每对可行但全局无共同时，输出最小冲突子集并 `contradiction`，不出单；
  - 孔距区间宽度闸门 `0.10 mm` + 双点原证（可选对存储帧做像素 support/亮度核验）；
  - 夹尺候选：旧单开单尺端坐标匹配（容差 2 px）/显式标记即排除；
    对每个候选扫掠其在可行多边形上的全部回尺可能 `R`，求回尺后弦截集下各目标的最坏区间宽度，
    只有**每种相容实读**都使承诺轴宽度 ≤ 闸门才承诺；按覆盖轴数→最坏裕度→夹尺跨度→id 确定性单选；
  - 阶段二 `verify_return`：只认派量的两个原位；两端回照见证齐全才进换算；
    报其它原位/同长位置 → `wrong_positions`；缺端 → `awaiting_supplement`；
    先验证报数支持至少一套原换算（`return_incompatible` 否则），再按精炼后的同一对尺复核所签孔距，
    其余轴只给可信范围，不用旧统一毫米比。
- `notchfolio/section_order.py` — 两个注册工具
  `section-pair`（Section scale pair cross-check）、`section-return`（Section clamp return verification），
  含证据叠加图层（`section_ruler/section_choice/section_target/section_candidate`）与
  `SectionOrderRegistry`（`data/section_orders.sqlite3`，工单状态机 + 回照照片哈希存证
  `data/section_returns/<order_id>/`）。
- `notchfolio/web.py` — 新路由：
  - `POST /api/workspaces/<wid>/section-order/analyze`
  - `POST /api/workspaces/<wid>/section-order/save`（同时写标准 Result finding，可 Verify/Reproduce）
  - `GET  /api/workspaces/<wid>/section-orders`
  - `GET  /api/section-orders/<oid>`
  - `POST /api/section-orders/<oid>/return`（JSON 或 multipart `payload` + `end_0_photo/end_1_photo`）
- `static/section_pair.js` + `static/index.html` 新 “Section pair” 标签页（JSON 工单、Evaluate、
  Save finding、工单重开、回尺登记表），`static/survey.css` 样式，`static/section-example.json` 示例。
- `scripts/section_pair_tool.py` — `selftest`（20+ 断言，含矛盾陷阱/旧尺端排除/回尺三类拒收）、
  `evaluate`、`verify`、`make-fixture`。
- `scripts/section_pair_e2e.py` — 经 Flask test client 走完整 API + 持久化 + 回归的端到端脚本。
- `verification/ui_smoke.py` — Playwright/Chromium 浏览器冒烟（无 JS 错误，截图在本目录）。

## 复验命令

```bash
cd /workspace
PYTHONPATH=/workspace:/opt/pointwise-env/site-packages python3 scripts/section_pair_tool.py selftest
PYTHONPATH=/workspace:/opt/pointwise-env/site-packages python3 scripts/section_pair_e2e.py
NOTCHFOLIO_DATA=/workspace/data NOTCHFOLIO_PORT=8295 \
  PYTHONPATH=/workspace:/opt/pointwise-env/site-packages python3 -m notchfolio.web
PYTHONPATH=/opt/pointwise-env/site-packages python3 verification/ui_smoke.py
```

## 合成夹具上的已验证决策（**自检用，不是真实工单答案**）

夹具 `verification/fixture/`（真值 sx=1.32、sy=1.68，图 1000×720）：
3 根斜尺 + H/V 孔距各一（跨度均 190 px）+ 4 个夹尺候选（含与旧开单尺端重合的 COLD 陷阱）。

引擎结果（与 `data/` 中 finding/order 一致）：

- 3 尺共有时存在共享对；原孔距区间 H 宽 0.1814 mm、V 宽 0.5204 mm，**均不满足 0.10 闸门**；
- COLD 因命中 `old_endpoint_1@60,60` 被排除；
- CH（纯横）只能稳健覆盖 H（回尺后最坏 V 宽 0.2579）；CD（对角）两轴最坏 0.114/0.105 均差一点不达标；
- **单选 CV = 黑色原位 PE–PF：像素 (520,520)–(520,660)（纯竖，140 px）**，
  对全部可行回尺读数 H 最坏宽 0.0969 ≤ 0.10、V 最坏宽 0，承诺两轴；
- 按真值回尺一口报数 235.200 mm、两端回照见证齐全 → `verified_signed`：
  H 精炼区间 [250.7252, 250.8245]（宽 0.0969，可签），V 精炼为 319.210 mm（宽 0）；
- 换候选报数 → `wrong_positions`；缺一端见证 → `awaiting_supplement`；报 50 mm → `return_incompatible`。
- 通用 `/measure` 保存的 `section-pair` finding Reproduce `match=True`（报告与 6 个平面全部一致）。

## 真实工单待办（intake 记录）

- Survey：`装订钻模搬机位复核 · gsb_solo_200_20（待原图与点读证据）`
  id `04b0e7ad2b9e4d428234cf55add8fe5f`
- Intake order：`bce8fb6c4d90431495d87511e1087627`，phase `awaiting_original_observations`
- 需要的输入：① 搬机位原图导入该 survey；② 每根采用斜尺的两端像素坐标 + 工卡实长上下限
  （两端实照）；③ H/V 两个孔距目标点对与原证；④ 候选黑色原位夹尺对坐标/标签；
  ⑤ 旧单开单尺端坐标（独立见证排除表）。
- 数据齐备后在 “Section pair” 标签页粘贴 JSON（或经 API）执行 Save finding，
  引擎即给出唯一具体夹尺对、承诺轴与缺口说明；外测后用同一面板登记一口报数与两端回照。
