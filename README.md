# 小屋精靈：家庭 LINE 小管家

一個部署在雲端的 LINE 機器人（原名小wu）。叫「小屋精靈」「小屋」或「小wu」都會回應。目標是成為家庭群組的小管家，目前完成「被點名才回應」。

- 服務首頁：https://winny-line-bot.onrender.com （免費方案，閒置後第一次開啟需要等待）
- 技術：Python、Flask、LINE Messaging API（SDK v3）、gunicorn、Render、GitHub

## 目前功能

| 傳送內容 | 回應 |
|---|---|
| `小屋`、`小屋精靈`、`小wu` | 我在！有什麼事嗎？ |
| `小屋 晚餐吃什麼` | 小屋精靈收到：晚餐吃什麼 |
| `小WU，早安`（大小寫皆可） | 小屋精靈收到：早安 |
| `大家好`、`我問小屋`（不是以名字開頭） | 不回應 |

「被點名才回應」於 2026/12/4 以手機一對一聊天測試（當時名稱為小wu）。目前是固定規則判斷，尚未使用 AI 模型；尚未在群組中測試。

## 運作流程（泳道）

```mermaid
sequenceDiagram
    participant U as 使用者
    participant L as LINE 平台
    participant W as 小屋精靈（Render / Flask）
    U->>L: 傳送訊息
    L->>W: POST /callback（附簽章）
    W->>W: 驗證簽章
    alt 簽章不符
        W-->>L: 400 拒收
    else 簽章正確，且以名字開頭
        W->>L: 用 reply token 回覆
        L->>U: 顯示回覆
    else 沒有點名
        W-->>L: 200 OK，不回覆
    end
```

比喻：LINE 像郵局，把信寄到小屋精靈的收件櫃台；櫃台先核對印章，再看信上有沒有叫到自己。

## 資安與隱私

- 以 `X-Line-Signature` 驗證請求確實來自 LINE
- 金鑰只放在本機 `.env`（不進 git）與 Render 環境變數
- 程式不記錄訊息內容與使用者 ID
- Render 的 GitHub 授權只開放這一個 repo（最小權限）

## 本機執行

1. `pip install -r requirements.txt`
2. 複製 `.env.example` 為 `.env`，填入 LINE 的兩個金鑰
3. `python app.py`（預設 port 5000）
4. 用 ngrok 等隧道工具取得公開網址，在 LINE Developers 設定 Webhook 為 `<網址>/callback`

## 部署（Render）

- Build：`pip install -r requirements.txt`
- Start：`gunicorn app:app`
- 環境變數：`LINE_CHANNEL_ACCESS_TOKEN`、`LINE_CHANNEL_SECRET`
- 開啟 Auto-Deploy：push 到 `main` 即自動部署，出問題可 Rollback

## 遇到的問題與解法

| 問題 | 原因 | 解法 |
|---|---|---|
| LINE Webhook Verify 逾時 | 免費服務休眠，喚醒太慢 | 先開首頁叫醒再 Verify |
| 預設為付費方案 | Instance Type 預設 Starter | 手動改為 Free |
| GitHub 頭像沒有對應帳號 | git email 打錯 | 改用 noreply email 後重新提交 |

## 限制

- 以「小屋」開頭的一般句子（例如「小屋裡好熱」）也會觸發回應
- 免費服務閒置 15 分鐘後休眠，喚醒期間的訊息可能無法回覆
- 免費服務的本機檔案不保存，之後的點數系統需要外部資料庫

## 開發階段

- [x] 本機原句回覆機器人
- [x] 上 GitHub、部署 Render
- [x] 被點名才回應
- [ ] 人設與 AI 對話
- [ ] 點數系統（SQL）
- [ ] 天氣與行事曆提醒
- [ ] 文章摘要與 AI 新聞

## 對應 iPAS AI 應用規劃師（中級）

- L21302 部署：雲端平台、持續部署、版本回溯
