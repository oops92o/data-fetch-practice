// 미국 국채 10년물·30년물 입찰 위젯 (Scriptable) — data-fetch-practice 의 treasury.json 을 읽어요
//
// 설치 방법
// 1. Scriptable 앱에서 + 를 눌러 새 스크립트를 만들고 이 파일 내용을 통째로 붙여넣어요.
// 2. ▶ 버튼으로 실행하면 미리보기가 떠요.
// 3. 홈 화면에 Scriptable '중간' 위젯을 추가하고, 위젯 편집 → Script 에서 이 스크립트를 골라요.
//    (작은 위젯에 넣으면 10년물·30년물 중 최근 입찰 하나만 보여요)
//
// 읽는 법
//   수요 강함/보통/약함 = 직전 6회 평균과 비교 (응찰률 ±0.05배, 간접 ±3%p, 딜러 ±2%p 중 2개 이상이 같은 쪽)
//   간접 = 해외 중앙은행 등 해외 수요, 딜러 = 팔다 남아 딜러가 떠안은 물량(낮을수록 좋음)
//   데이터는 GitHub Actions 가 한국시간 평일 08:10·20:50 에 갱신해요 (입찰은 한국 새벽 3시쯤 끝나요)

const URL = "https://raw.githubusercontent.com/oops92o/data-fetch-practice/main/treasury.json"
const GRADE_COLOR = { "강함": new Color("#d1242f"), "보통": Color.gray(), "약함": new Color("#1f6feb") }

async function loadData() {
  const req = new Request(URL + "?t=" + Date.now())
  req.timeoutInterval = 15
  return await req.loadJSON()
}

const md = s => (s ? Number(s.slice(5, 7)) + "/" + Number(s.slice(8, 10)) : "-")
const bp = v => (v === null || v === undefined ? "" : (v > 0 ? " +" : " ") + v.toFixed(0) + "bp")

function addAuction(w, a, compact) {
  const g = a.grade || {}
  const head = w.addStack()
  head.centerAlignContent()
  const t = head.addText(a.term + "년물 " + md(a.date) + (a.reopen ? " 재발행" : ""))
  t.font = Font.semiboldSystemFont(12)
  head.addSpacer()
  const gl = head.addText(g.label ? "수요 " + g.label : "-")
  gl.font = Font.boldSystemFont(12)
  gl.textColor = GRADE_COLOR[g.label] || Color.gray()

  const y = w.addText(a.high_yield.toFixed(3) + "%" + bp(a.yield_chg_bp))
  y.font = Font.boldSystemFont(compact ? 18 : 16)

  const avg = g.avg || {}
  const line = w.addText("응찰 " + a.btc.toFixed(2) + "배" + (avg.btc ? "(" + avg.btc.toFixed(2) + ")" : "") +
    " · 간접 " + Math.round(a.indirect) + "%" + (avg.indirect ? "(" + Math.round(avg.indirect) + ")" : "") +
    " · 딜러 " + Math.round(a.dealer) + "%" + (avg.dealer ? "(" + Math.round(avg.dealer) + ")" : ""))
  line.font = Font.systemFont(10)
  line.textColor = Color.gray()
  line.minimumScaleFactor = 0.7
}

async function createWidget() {
  const w = new ListWidget()
  w.backgroundColor = Color.dynamic(new Color("#ffffff"), new Color("#1c1c1e"))
  w.setPadding(10, 12, 10, 12)
  let d
  try {
    d = await loadData()
  } catch (e) {
    w.addText("treasury.json 을 못 받았어요")
    return w
  }
  const title = w.addText("🇺🇸 미 국채 입찰  (괄호 = 직전 6회 평균)")
  title.font = Font.semiboldSystemFont(11)
  title.textColor = Color.gray()
  w.addSpacer(4)

  const small = config.widgetFamily === "small"
  const list = ["10", "30"].map(k => d.latest[k]).filter(Boolean)
  const shown = small ? [list.sort((a, b) => (a.date < b.date ? 1 : -1))[0]] : list
  shown.forEach((a, i) => {
    if (i) w.addSpacer(6)
    addAuction(w, a, small)
  })

  w.addSpacer()
  const up = (d.upcoming || [])[0]
  const foot = w.addText((up ? "다음: " + up.term + "년물 " + md(up.date) + " · " : "") + "갱신 " + d.updated.slice(5))
  foot.font = Font.systemFont(9)
  foot.textColor = Color.gray()
  if ((d.warn || []).length) {
    const wn = w.addText("⚠️ " + d.warn[0])
    wn.font = Font.systemFont(9)
    wn.textColor = new Color("#d97706")
    wn.lineLimit = 1
  }
  w.refreshAfterDate = new Date(Date.now() + 3 * 60 * 60 * 1000)   // 3시간마다 새로고침
  return w
}

const widget = await createWidget()
if (config.runsInWidget) Script.setWidget(widget)
else await widget.presentMedium()
Script.complete()
