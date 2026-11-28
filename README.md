# 大阪市内 ポケカ／ワンピースカード 抽選情報コレクター（MVP）

大阪市内（天王寺・阿倍野／梅田／心斎橋／日本橋・なんば／東住吉を優先）の
「ポケモンカード」「ワンピースカード」の抽選販売情報をネットから自動で集め、
スマホで見やすい一覧ページ（`docs/index.html`）を作るツールです。

> **このツールは情報収集と表示だけを行います。**
> 抽選への申込・ログイン・購入は一切自動化していません。申込は一覧のリンクからご自身で行ってください。

## できること

- 情報源は `sources.yaml` に書いてあり、追加・削除・無効化ができます
- LivePocket の検索結果から **会場住所が「大阪市」のもの** だけを取り込みます
- 公式サイト（ポケモンセンターオンライン、ONE PIECEカードゲーム公式）の「抽選」お知らせを拾います
- 店頭QR方式の店舗（古本市場 東住吉店）は、LivePocket内検索＋（任意で）Web検索APIで申込URLを探します
  - 見つけたURLは必ずページを開き、**会場名／販売元がその店舗であることを確認してから**登録します（別店舗のURLは捨てます）
  - 見つからなければ「要来店（店頭QR）」として店舗名（と手入力した受付期間）を表示します
- SQLite（`data/lotteries.db`）に保存。タイトル＋店舗＋締切日＋URLで重複排除、初検出日時を保持
- 締切を過ぎたもの・サイト上で「販売終了」のものは「終了」扱い（初期表示では隠れます）
  - 締切がわからず開始日だけわかる告知は開始から5日、日付がまったくわからないものは見つけてから一定日数（stale_days）で「終了」扱い
- 一覧は締切が近い順。カテゴリ・エリアで絞り込み。「新着48h」「締切24h以内」「Web申込」「要来店QR」バッジ
- 取れなかった項目は空欄のまま（**推測で埋めません**。年が書かれていない日付も空欄、原文は「受付期間」に表示）

## 守っているルール

| ルール | 実装 |
|---|---|
| アクセスは1秒に1回まで | 全サイト共通で1秒以上の間隔（`min_interval_sec` を小さくしても1.0秒に引き上げ） |
| robots.txt を尊重 | 取得前に必ず確認。禁止パス・robots.txt が 401/403/5xx・確認不能のときは取得しない |
| ログイン必須・CAPTCHA は対象外 | ログインページへ転送されたら・CAPTCHA/ボット確認ページを検出したら中身を使わない |
| 申込・購入はしない | GET のみ。フォーム送信・POST・ログインのコードはありません |
| LINE | 既存チャットの自動読み取りは作っていません（公開APIがないため）。将来の拡張扱い |

各サイトの**利用規約は自動では確認できません**。新しい情報源を追加するときは、その都度ご自身で利用規約を確認してください。

## 実行方法（ローカル）

```bash
pip install -r requirements.txt
python main.py
```

- 実行後に `docs/index.html` をブラウザで開くと一覧が見られます
- 情報源ごとの結果（件数・取れなかった理由）は画面の最後と `docs/report.json` に出ます
- よく使うオプション
  - `python main.py --only livepocket` … 一部の情報源だけ実行（カンマ区切りで複数可）
  - `python main.py --render-only` … 取得せず、保存済みデータからHTMLだけ作り直す
- テスト: `pip install pytest && python -m pytest -q`（ネット接続なしで動きます）

### Web検索API（ネット告知・Xで公開された抽選URL・量販店の抽選）

次の情報源は Web検索API の検索結果（タイトル・URL・抜粋）から拾います。キーを設定したときだけ動きます。

- X などで公開された LivePocket の抽選URL（大阪市内のエリア名が書かれたもの）
- ヨドバシ・ドット・コム／イオンスタイルオンライン／イトーヨーカドー あべの店・アリオ八尾・アリオ鳳／ビックカメラ なんば店／ゲオ／ヤマダデンキ／ドラゴンスター 日本橋本店／晴れる屋2／ジョーシン（アプリ抽選）

設定するキー（どちらか一方）:

- `BRAVE_API_KEY`（Brave Search API。カード登録が必要で、毎月の無料クレジットは約1,000回分）
- `GOOGLE_CSE_KEY` と `GOOGLE_CSE_CX`（Google Custom Search JSON API。新規受付状況はGoogle側で要確認）

使用回数は `settings.search_max_queries_per_run`（既定6回／実行）で抑えています。6時間ごとの実行で月およそ840回です。
検索エンジンの画面を直接スクレイピングすることはしません（公式APIのみ）。検索結果のリンク先（X など）も開きません。
日付は抜粋に年まで書かれているときだけ使い、店舗名がわからないものは「店舗未確認」と表示します。

## GitHub Actions で6時間ごとに自動更新

1. このフォルダを GitHub のリポジトリとして push
2. **Settings → Actions → General → Workflow permissions** を「Read and write permissions」にする
3. （任意）**Settings → Secrets and variables → Actions** に `BRAVE_API_KEY` などを登録
4. **Settings → Pages** で「Deploy from a branch」→ ブランチ `main`、フォルダ `/docs` を選ぶ
5. **Actions → update-lottery-list → Run workflow** で一度手動実行して動作確認

以降は `.github/workflows/update.yml` により6時間ごと（UTCの毎時17分、0/6/12/18時台）に実行され、
`docs/` と `data/` に変更があれば自動でコミットされます。
スマホでは GitHub Pages のURL（`https://<ユーザー名>.github.io/<リポジトリ名>/`）を開いてください。
ページには `noindex` を付けていますが、公開リポジトリの Pages は誰でも見られる点にご注意ください。

## Xのアカウントを見張る（X API・従量課金）

`sources.yaml` の `x_accounts` の `accounts` に書いたアカウントの新しい投稿だけを6時間ごとに読み、
《店舗名（大阪府）》のブロックにある抽選URL（LivePocket など）を店舗名とセットで取り込みます。
GitHub の Secrets に `X_BEARER_TOKEN` を登録したときだけ動きます。料金は投稿の読み取り1件あたり約0.005ドルで、
1回の読み取りは `max_posts_per_run` 件までに抑えています。大阪市内のエリア名が店舗名に無い店舗は
`allow_stores` に足すと取り込みます（除外した店舗名は `docs/report.json` の notes に出ます）。

## 見つけた抽選を手で追加する（manual.yaml）

Xの投稿や店頭で見つけた抽選は、`manual.yaml` に書き足すと次の自動更新で一覧に載ります。
スマホでも GitHub でファイルを開き、鉛筆マーク（Edit）で編集して「Commit changes」を押すだけです。
書き方はファイルの先頭に例があります。締切を過ぎたものは自動で「終了」になります。

## 店舗・情報源の追加方法

`sources.yaml` の `sources:` に1ブロック追加するだけです。`id` は重複しない英数字にしてください。

### A. 店頭QR方式の店舗を追加する（例: 古本市場 ○○店）

```yaml
  - id: furu1_xxxx
    name: "古本市場 ○○店（店頭QR）"
    type: qr_search
    enabled: true
    store: "古本市場 ○○店"          # 一覧に出す店舗名
    area: "天王寺・阿倍野"           # 一覧のエリア
    match: ["古本市場", "○○"]        # LivePocket の会場名/販売元にこれが全部含まれれば、この店舗のURLと判定
    livepocket_keywords: ["古本市場 ○○"]   # LivePocket内検索（APIキー不要）
    queries:                          # Web検索API用（任意）
      - '"古本市場" "○○店" 抽選 livepocket.jp'
    manual_period: ""                 # 店頭で見た受付期間を手で書くと「要来店」欄に表示
```

`match` は必ず店舗を特定できる語にしてください（「古本市場」だけだと他店舗のURLを取り込んでしまいます）。

### B. LivePocket で抽選をする店舗を追加する

`id: livepocket` の `keywords` に店舗名を足します（例: `"カードラボ なんば"`）。
大阪市外の会場は住所で自動的に除外されます。

### C. 「抽選」お知らせが出る公式サイト・店舗サイトを追加する

```yaml
  - id: shop_news_xxxx
    name: "○○ショップ（お知らせ）"
    type: html_links
    enabled: true
    url: "https://example.jp/news/"   # お知らせ一覧ページ
    store: "○○ショップ 日本橋店"
    area: "日本橋・なんば"
    link_must_contain: ["抽選"]       # リンク文字列にこれが全部含まれるものだけ拾う
    link_href_pattern: ""             # URLの絞り込み（正規表現、空なら無し）
    default_category: ""              # 判定できない場合のカテゴリ（空なら除外）
    method: ""                        # 申込方法の表示（空なら詳細ページに LivePocket リンクがあれば自動）
    follow_detail: true               # 詳細ページを開いて期間等のラベルを読む
```

### D. 中身が入れ替わる抽選ページを見張る（例: Joshin web）

```yaml
  - id: joshin_web
    name: "Joshin webショップ（抽選販売ページ）"
    type: page_watch
    url: "https://joshinweb.jp/toy/c_chusen.html"
    store: "Joshin webショップ"
    area: "オンライン"
```

ページ内の見出し（ポケモンカードゲーム／ONE PIECEカードゲームなど）ごとに1件として登録し、「受付は終了」と書かれていれば終了扱いにします。

### E. 対象外の店舗を記録しておく

```yaml
  - id: xxxx
    name: "○○店"
    type: excluded
    enabled: true
    store: "○○店"
    reason: "会員ログイン必須のため対象外"
```

### 削除・一時停止

ブロックを削除するか、`enabled: false` にします。

### エリア・カテゴリの判定を変える

`settings.areas`（住所に含まれる語 → エリア名）と `settings.categories`（本文に含まれる語 → カテゴリ）を編集します。

## ファイル構成

```
main.py                     実行入口
sources.yaml                情報源・エリア・カテゴリの設定
lottery/http.py             robots.txt確認・1秒間隔・ログイン/CAPTCHA検出つきの取得
lottery/collectors/         情報源ごとの取得処理（livepocket / html_links / qr_search）
lottery/search.py           Web検索API（Brave / Google CSE）
lottery/storage.py          SQLite保存・重複排除・終了判定
lottery/render.py           docs/index.html・docs/data.json の生成
docs/report.json            直近の実行結果（情報源ごとの件数と理由）
tests/                      オフラインで動くテスト（HTMLの見本つき）
```

## 既知の制限（MVP）

- **GitHub Actions からは LivePocket が取れません。** GitHub のサーバーからのアクセスにはボット確認（WAFチャレンジ）が返るため、ルールどおり取得をやめます。LivePocket の店舗抽選はパソコンで `python main.py` を実行したときに取り込まれます（Web検索で見つかった LivePocket URL は、GitHub 上でも「店舗未確認」として表示されます）

- サイトのHTML構造が変わると取れなくなることがあります。`docs/report.json` の `notes` を見て `lottery/collectors/` を調整してください
- ポケモンセンターオンラインの抽選期間は画像で掲載されることがあり、その場合は期間が空欄になります（タイトルと情報源リンクは表示）
- ポケモンセンターオーサカ／オーサカDX の店舗ページ（pokemon.co.jp/shop 配下）は robots.txt で禁止されているため取得しません
- ドラゴンスターの抽選は会員ログインが必要なため対象外です
