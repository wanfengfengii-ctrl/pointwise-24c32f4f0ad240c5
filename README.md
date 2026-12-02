# 柳桥社区电台延时播出服务

主持人录入开场录音和社区公告，导播固定素材修订与过场空拍。节目按整数拍送播。值班员可以在延时窗口提交消音，送播应答丢失时可以核对哪些帧实际已经送出。复盘员在实送覆盖完整后保存现场报告，供下一班按号复领。

## 运行

需要 Python 3.11 标准库。在物化后的项目根目录执行。

```sh
python3 -B check_project.py
python3 -B -m desk.console demo
python3 -B -m desk.console serve --desk-db desk.sqlite --air-db air.sqlite --desk-port 8765 --air-port 8766
```

演示在一对新临时库中录入 `samples/day.json`，开场后依次实送原声、替代静音及过场空拍，再打印原结单与实际收场报告。`serve` 在 `127.0.0.1` 监听，启动时打印两个端点。两库初始化可重复执行，保留用户提交的数据。以同样的数据库路径重开即可查旧结果。实送流在本机演练中指播出库已提交的音频追加记录。

## 材料和拍钟

节目使用 8000 Hz、单声道、每样本 2 字节、有符号 16 位小端 PCM，每帧 160 个样本。320 字节为一帧，时长 20 毫秒，数字零编码为全零字节。素材偏移从 0 开始，节目帧号从 1 开始。开场后满 20 毫秒可送第 1 帧，依次类推。拍钟计算使用持久化开场时刻和整数纳秒。单份节目最多 180000 拍。每个 JSON 请求体最多 8 MiB。

录入材料的请求例子如下，其中 `audio_b64` 是完整 PCM 帧的标准 Base64 编码。`
` 不属于编码内容。样例 `frame_samples` 每个值代表该示范帧重复的有符号 PCM 样值，由演示转换后通过同一录入入口送入。

```json
{"clip":"opening","format":{"rate_hz":8000,"channels":1,"sample_bytes":2,"samples_per_frame":160},"audio_b64":"<完整帧的 Base64>"}
```

节目单以有序列表提交，素材段写明实际修订号。下面的节目共三拍，空拍排在两段录音之后。

```json
{"session":"weekday","rundown":[{"clip":"opening","revision":1,"offset":0,"count":1},{"clip":"notice","revision":1,"offset":0,"count":1},{"empty":1}]}
```

## JSON HTTP

下列路径均使用 POST 和 JSON 对象。成功响应是 `{"result":...}`，业务拒绝是 `{"error":"错误码"}`。标识是长度不超过 128 的非空文本，大小写有别。`session` 是场次号，`operation` 是场次内的原操作号。送播和消音各有独立的编号空间。读取类操作使用 POST 携带参数，详见下表。

| 端点 | 路径 | 请求字段 | 结果 |
| --- | --- | --- | --- |
| 控制台 | `/material_add` | `clip, format, audio_b64` | 不可变 `revision` 和 `frames` |
| 控制台 | `/material_get` | `clip, revision` | 指定修订的素材帧数 |
| 控制台 | `/session_open` | `session, rundown` | 场次、跨度和冻结逐帧出处 |
| 控制台 | `/session_get` | `session` | 场次状态、跨度、逐帧出处和已有报告号 |
| 控制台 | `/dispatch_status` | `session` | 已派发到的 `cursor`，未派发时为 0 |
| 播出端 | `/frame_send` | `session, operation, frame` | 首次实送的帧、原操作号、类型、音频和素材出处 |
| 播出端 | `/frame_receipt` | `session, frame` | 原实送回执 |
| 播出端 | `/air_history` | `session` | 按帧号排列的实送回执，暂无实送时为空列表 |
| 控制台 | `/redaction_submit` | `session, operation, first, last` | `pending` 或 `confirmed` 的值班单 |
| 控制台 | `/redaction_status` | `session, operation` | 原单待查状态或原结单 |
| 控制台 | `/session_close` | `session` | `incomplete` 或 `closed`，收场时返回固定报告 |
| 控制台 | `/review_get` | `report_id` | 固定报告，包括逐帧出处、类型、消音单和覆盖摘要 |
| 控制台 | `/review_list` | 空对象 | 已签发的报告号列表 |

素材缺失、越界或残帧应答 404 或 422。失败的开场不占场次号。未来帧、未轮到的帧和原号异参应答 409。重送已实送的帧返回首执，原执的操作号和实送计数保持原样。链路暂不可达时，直接送播请求可返回 503，原号可重投或通过实送回执查询。

音频交付类型为 `original`、`empty` 或 `redacted`。原素材即使恰为全零仍属 `original`。显式空拍始终保有 `empty` 类型和空出处，替代静音保有原素材出处。已结消音单中的 `frames` 按帧列出 `sent_original`、`sent_silence` 或 `must_silence`。这是一次区间生效时的分类。之后的送播不会改写原结单，区间外照常送出。控制台尚未得到匹配的端侧结局时返回 `pending`。查询只查原单，同号同参可在重开后继续投递或复领，异参应答 409，未登记单应答 404。已收场可续办已登记原单，新消音单返回 409。

收场核对播出库实送记录。只有派发记录的帧仍列为缺失，`incomplete` 不会签发报告。实送证据暂不可达时也保留场次。报告按节目位置留存逐帧实送类型、不可变素材出处和相关消音单。签发时未取得端侧结局的原单在报告中为 `pending`。签发后的报告和原收场号可重复领取。

`/internal_candidate`、`/internal_session`、`/internal_custody`、`/internal_audio`、`/air_apply_redaction`、`/air_redaction_status` 和 `/air_close_snapshot` 是两个本机端点之间的交接路径。控制台准备冻结候选，播出端提交首次交付，再独立返回回执。限容场的首送在播出库落账前先把实际类型、出处和完整实送 PCM 交给控制台保管；播出库只留最新的 `hot_frames` 帧音频，其余帧的首执元数据照留。脱离编排素材复领或收场时，播出端按原首执摘要向控制台取回同场同帧的保管音频。收场证据中的实送与端侧原单来自同一次播出库读取。
