# AI 桌寵

住在 Windows 桌面上的 AI 角色。會聊天、記得你說過的事、提醒你休息，也能換成你自己的 Live2D 角色和聲音。

![內建角色的表情](docs/expressions.png)

## 下載

到 [Releases](https://github.com/cant117/AI_Desktop_Pet/releases/latest) 下載 `AI_Desktop_Pet.zip`，解壓縮後執行 `AI_Desktop_Pet.exe`，不需要安裝 Python。

- 需要 64 位元的 Windows 10 或 11
- 聊天可以用內建大腦（免費、免註冊），也可以用自己的 AI 服務金鑰或 Ollama
- Windows 可能會顯示「已保護您的電腦」，因為程式沒有數位簽章

## 內建大腦

第一次啟動時選「下載內建大腦」，下載完就能聊天，之後不需要網路或金鑰，對話也不會離開你的電腦。
之後可以在控制面板的「API 連線」切換或刪除模型。

| 模型 | 下載大小 | 使用時的記憶體 | 特色 |
| --- | --- | --- | --- |
| Qwen3.5 4B（建議） | 2.7 GB | 約 4～6 GB | 角色感較好，比較會用工具 |
| Gemma 4 E2B | 3.3 GB | 約 2～3 GB | 回覆較快，語氣較客氣 |

- 檔案放在 `%LOCALAPPDATA%\AI_Desktop_Pet\brain`，下載中斷可以接著下載
- 15 分鐘沒聊天就會自動關閉模型，把記憶體還給電腦，下次說話時再載入
- 有合適的獨立顯示卡時會自動使用。玩遊戲會卡的話，可以在同一頁關掉
- 內建大腦看不懂圖片，要用「看螢幕」請另外設定服務。小模型有時會說錯，重要的事請再確認
- 執行程式是 [llama.cpp](https://github.com/ggml-org/llama.cpp)（MIT），模型是 [Qwen3.5](https://huggingface.co/Qwen/Qwen3.5-4B) 與 [Gemma 4](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf)（都是 Apache-2.0），從原網站下載，不包含在本程式裡

## 從原始碼啟動

雙擊 `啟動.bat`，或執行 `python pet.py`（會顯示錯誤訊息，方便除錯）。
換新電腦時先執行 `pip install -r requirements.txt`。

## 操作

- 拖曳可以移動，單擊會有反應，雙擊打開控制面板，右鍵開選單
- 滑鼠移到桌寵上會出現互動按鈕和輸入列
- 可以直接說「十分鐘後提醒我喝水」「每天早上八點叫我起床」「幫我開 Discord」「看看我的螢幕」「我要專心 40 分鐘」
- 在任何程式按 `Ctrl+Alt+P` 叫出輸入框，可在「外觀與啟動」更換
- 把文字檔或圖片拖到桌寵身上，確認後可以請牠摘要、翻譯或解釋

## 角色、關係與作息

- 每個角色有自己的人設、聲音、記憶和好感度，切換角色時一起切換
- 好感與心情在本機計算，會影響語氣，不想要可以在「關係與記憶」關閉
- 專注模式期間牠會保持安靜，時間到才叫你休息
- 離開電腦一陣子牠會打瞌睡，回來時會打招呼，太晚會催你睡覺
- 每天第一次見面會做簡報，在「互動與作息」填城市就會附上天氣
- 開機自動啟動預設關閉，在「外觀與啟動」打開

## 自訂音色

預設聲音是微軟的「曉伊」調成的少女音。在控制面板的「語音」可以拉「音調」「語速」「少女感」，每個角色分開記錄。

控制面板 →「語音」→「匯入音色」。微軟的 300 多種音色免費，不用設定。

要用其他雲端配音，先在同一頁的「配音服務」新增服務並貼上金鑰，再搜尋音色庫，
或貼上在網站上找到的音色 ID。匯入的音色會給目前的角色使用，每個角色可以不同。

| 服務 | 可以貼上什麼 |
| --- | --- |
| Fish Audio | 音色頁面網址或 ID。`s3-pro-free` 模型免費，但有合理使用量限制、不能調語速，回應也較慢 |
| ElevenLabs | Voice ID，或音色庫的分享網址 |
| MiniMax | voice_id。中國大陸帳號的 Base URL 改成 `https://api.minimaxi.com` |
| SiliconFlow | `speech:` 開頭的音色 ID。國際版的 Base URL 改成 `https://api.siliconflow.com/v1` |
| 其他 | 任何提供 OpenAI 相容 `/audio/speech` 的服務，包含自己電腦上的 |

AI 寫完第一句就會開始念，後面的句子邊播邊準備。
雲端配音失敗時，會先用內建聲音代替並跳出通知。請不要複製沒有同意的真人聲音。

## 資料會傳到哪裡

| 內容 | 傳送對象 |
| --- | --- |
| 對話、記憶、拖進來的檔案、簡報內容 | 你選的聊天服務。用內建大腦時不會離開你的電腦 |
| 螢幕截圖、圖片 | 你選的看螢幕服務 |
| 朗讀的文字 | 微軟 Edge 語音，或你選的配音服務 |
| 麥克風錄音 | Google 語音辨識 |
| 城市名稱 | Open-Meteo（台灣縣市只傳座標） |

## 接入自己的 API

控制面板 →「API 連線」→「新增服務」，選服務商、貼上金鑰、按「取得列表」挑模型、按「測試連線」，
最後在上方「聊天使用」選它。

| 格式 | 適用 |
| --- | --- |
| OpenAI 相容 | DeepSeek、OpenAI、Gemini、OpenRouter、Ollama、LM Studio 與其他相容服務 |
| Claude 原生 | Anthropic API |

「看螢幕使用」可以另外指定一個看得懂圖片的模型。選本機 Ollama 時截圖不會離開電腦，選雲端服務則會上傳。

## 新增 Live2D 模型

控制面板 →「Live2D 角色」→「匯入角色」，選模型資料夾或 ZIP，也可以直接拖進視窗。
支援 Cubism 3 以上（有 `.model3.json`）的模型；RAR、7z 請先解壓縮。

匯入後可以改名、調整縮放與位置，並指定每種情緒要用哪個表情或動作。
情緒會先依檔名自動對應，關鍵字在 `petapp/live2d.py` 的 `MOOD_KEYWORDS`。
模型檔案存放在 `web/`，刪除角色時會移到資源回收筒。
內建貓娘是用 `web/catgirl.js` 畫的原創角色，不需要網路，也不能刪除。

## 打包分享

先執行 `pip install pyinstaller`，再執行 `python build.py`，成品在 `dist/AI_Desktop_Pet.zip`。
裡面不含任何 Live2D 模型、金鑰、設定或記憶。打包版的使用者資料存在 `%APPDATA%\AI_Desktop_Pet`。

## 程式結構

| 檔案 | 內容 |
| --- | --- |
| `pet.py` | 執行入口 |
| `petapp/brain.py` | 角色、對話、專注、作息、簡報的控制中心 |
| `petapp/state.py`、`bond.py` | 各角色的記憶、日記與好感度 |
| `petapp/memory.py` | 記憶整理與提醒事項 |
| `petapp/system.py` | 快捷鍵、閒置偵測、開機啟動 |
| `petapp/files.py`、`weather.py` | 讀取拖放的檔案、天氣 |
| `petapp/llm.py` | AI 服務連線、串流、工具呼叫 |
| `petapp/tools.py` | AI 可以使用的電腦工具 |
| `petapp/workers.py` | 背景執行緒 |
| `petapp/pet_window.py` | 桌寵視窗 |
| `petapp/panel.py` | 控制面板 |
| `petapp/live2d.py` | Live2D 角色匯入與設定 |
| `petapp/voice.py`、`tts.py` | 朗讀、語音輸入、雲端配音 |
| `petapp/config.py` | 設定與金鑰加密 |

測試：`python -m unittest discover tests`

## 授權

程式與內建角色以 [GPL v3](LICENSE) 授權。修改後公開散布時，也要以相同授權提供原始碼。

本專案不含任何 Live2D 模型。匯入模型時，會從網路載入 Live2D 公司的 Cubism Core，其使用受該公司的授權條款規範。
匯入的模型與音色，請自行確認你有權使用。
