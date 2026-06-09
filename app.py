import streamlit as st
import yfinance as yf
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from openai import OpenAI
import pdfplumber
import io
import feedparser
import requests
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, timezone
import urllib.parse

# 국내 주식 11개 (Yahoo Finance 티커)
STOCKS = {
    "삼성전자": "005930.KS",
    "SK하이닉스": "000660.KS",
    "LG에너지솔루션": "373220.KS",
    "삼성바이오로직스": "207940.KS",
    "현대차": "005380.KS",
    "POSCO홀딩스": "005490.KS",
    "카카오": "035720.KS",
    "NAVER": "035420.KS",
    "셀트리온": "068270.KS",
    "기아": "000270.KS",
    "레인보우로보틱스": "277810.KQ",
}

# OpenDart corp_code 매핑 (stock_code 기준)
CORP_CODES = {
    "삼성전자": "00126380",
    "SK하이닉스": "00164779",
    "LG에너지솔루션": "01515323",
    "삼성바이오로직스": "00877059",
    "현대차": "00164742",
    "POSCO홀딩스": "00155319",
    "카카오": "00258801",
    "NAVER": "00266961",
    "셀트리온": "00413046",
    "기아": "00106641",
    "레인보우로보틱스": "01261644",
}

st.set_page_config(
    page_title="국내 주식 대시보드",
    page_icon="📈",
    layout="wide",
)

st.title("📈 국내 주식 대시보드")
st.markdown("---")

# 사이드바 설정
with st.sidebar:
    st.header("⚙️ 설정")
    period_options = {
        "1개월": "1mo",
        "3개월": "3mo",
        "6개월": "6mo",
        "1년": "1y",
        "2년": "2y",
    }
    selected_period_label = st.selectbox("조회 기간", list(period_options.keys()), index=2)
    selected_period = period_options[selected_period_label]

    selected_stocks = st.multiselect(
        "종목 선택",
        list(STOCKS.keys()),
        default=list(STOCKS.keys())[:5],
    )

    st.markdown("---")
    st.subheader("📢 OpenDart 설정")
    dart_api_key = st.text_input(
        "OpenDart API Key",
        type="password",
        placeholder="OpenDart API Key 입력",
        key="dart_api_key",
    )

    st.markdown("---")
    st.subheader("🤖 AI 챗봇 설정")
    api_key = st.text_input(
        "🔑 OpenAI API Key",
        type="password",
        placeholder="sk-...",
        key="openai_api_key",
    )

    st.markdown("**📄 PDF 업로드**")
    uploaded_pdf = st.file_uploader(
        "PDF 파일 선택",
        type="pdf",
        label_visibility="collapsed",
        key="pdf_uploader",
    )
    if "pdf_text" not in st.session_state:
        st.session_state.pdf_text = ""

    if uploaded_pdf is not None:
        if uploaded_pdf.name != st.session_state.get("pdf_name", ""):
            with st.spinner("PDF 추출 중..."):
                try:
                    with pdfplumber.open(io.BytesIO(uploaded_pdf.read())) as pdf:
                        pages_text = []
                        for i, page in enumerate(pdf.pages):
                            text = page.extract_text()
                            if text:
                                pages_text.append(f"[페이지 {i+1}]\n{text}")
                    st.session_state.pdf_text = "\n\n".join(pages_text)
                    st.session_state.pdf_name = uploaded_pdf.name
                    if "chat_messages" in st.session_state:
                        st.session_state.chat_messages = []
                except Exception as e:
                    st.error(f"PDF 오류: {e}")
                    st.session_state.pdf_text = ""
        if st.session_state.pdf_text:
            st.success(f"✅ {uploaded_pdf.name}\n({len(st.session_state.pdf_text):,}자)")
    else:
        st.session_state.pdf_text = ""
        st.session_state.pop("pdf_name", None)

    st.markdown("---")
    st.caption("데이터 출처: Yahoo Finance")


@st.cache_data(ttl=1800)
def fetch_dart_disclosures(corp_code: str, api_key: str, bgn_de: str, end_de: str,
                           pblntf_ty: str = "A", page_count: int = 15):
    """OpenDart 공시 목록 조회."""
    url = "https://opendart.fss.or.kr/api/list.json"
    params = {
        "crtfc_key": api_key,
        "corp_code": corp_code,
        "bgn_de": bgn_de,
        "end_de": end_de,
        "pblntf_ty": pblntf_ty,
        "page_no": 1,
        "page_count": page_count,
    }
    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        if data.get("status") == "000":
            return data.get("list", [])
        return []
    except Exception:
        return []


@st.cache_data(ttl=1800)
def fetch_dart_company_info(corp_code: str, api_key: str):
    """OpenDart 기업 개황 조회."""
    url = "https://opendart.fss.or.kr/api/company.json"
    params = {"crtfc_key": api_key, "corp_code": corp_code}
    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        if data.get("status") == "000":
            return data
        return {}
    except Exception:
        return {}


DART_PBLNTF_TYPES = {
    "전체": "A",
    "정기공시": "A",
    "주요사항보고": "B",
    "발행공시": "C",
    "지분공시": "D",
    "기타공시": "E",
    "외부감사관련": "F",
    "펀드공시": "G",
    "자산유동화": "H",
    "거래소공시": "I",
    "공정위공시": "J",
}


@st.cache_data(ttl=600)
def fetch_news(company_name: str, ticker: str, max_items: int = 6):
    """Google News RSS + yfinance 뉴스를 합쳐서 반환."""
    articles = []

    # 1) Google News RSS (한국어)
    try:
        query = requests.utils.quote(company_name)
        rss_url = f"https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"
        feed = feedparser.parse(rss_url)
        for entry in feed.entries[:max_items]:
            pub = ""
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                pub = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).strftime("%Y-%m-%d %H:%M")
            articles.append({
                "title": entry.get("title", ""),
                "link": entry.get("link", ""),
                "source": entry.get("source", {}).get("title", "Google News"),
                "published": pub,
            })
    except Exception:
        pass

    # 2) yfinance 뉴스 (영문 보완)
    try:
        stock = yf.Ticker(ticker)
        for item in (stock.news or [])[:3]:
            meta = item.get("content", item)
            title = meta.get("title", "")
            link = meta.get("canonicalUrl", {}).get("url", "") or meta.get("link", "")
            pub_ts = meta.get("pubDate", "")
            if title and link:
                articles.append({
                    "title": title,
                    "link": link,
                    "source": meta.get("provider", {}).get("displayName", "Yahoo Finance"),
                    "published": pub_ts[:10] if pub_ts else "",
                })
    except Exception:
        pass

    # 중복 제거 (URL 기준)
    seen, unique = set(), []
    for a in articles:
        if a["link"] not in seen:
            seen.add(a["link"])
            unique.append(a)
    return unique[:max_items]


@st.cache_data(ttl=300)
def load_stock_data(tickers_tuple, period: str):
    data = {}
    info_data = {}
    for name, ticker in tickers_tuple:
        try:
            stock = yf.Ticker(ticker)
            hist = stock.history(period=period)
            if not hist.empty:
                data[name] = hist
            info = stock.fast_info
            info_data[name] = {
                "현재가": getattr(info, "last_price", None),
                "시가총액": getattr(info, "market_cap", None),
                "52주 최고": getattr(info, "year_high", None),
                "52주 최저": getattr(info, "year_low", None),
            }
        except Exception:
            pass
    return data, info_data


def build_stock_context(hist_data: dict, info_data: dict, period_label: str) -> str:
    """현재 로드된 주식 데이터를 GPT 컨텍스트 문자열로 변환."""
    lines = [f"## 현재 로드된 국내 주식 데이터 (조회 기간: {period_label})\n"]
    for name, info in info_data.items():
        lines.append(f"### {name}")
        price = info.get("현재가")
        cap = info.get("시가총액")
        high52 = info.get("52주 최고")
        low52 = info.get("52주 최저")
        if price:
            lines.append(f"- 현재가: ₩{price:,.0f}")
        if cap:
            lines.append(f"- 시가총액: {cap/1e12:.2f}조 원")
        if high52:
            lines.append(f"- 52주 최고: ₩{high52:,.0f}")
        if low52:
            lines.append(f"- 52주 최저: ₩{low52:,.0f}")

        if name in hist_data and not hist_data[name].empty:
            hist = hist_data[name]["Close"]
            start_price = hist.iloc[0]
            end_price = hist.iloc[-1]
            pct = (end_price - start_price) / start_price * 100
            max_p = hist.max()
            min_p = hist.min()
            lines.append(f"- 기간 수익률: {pct:+.2f}%")
            lines.append(f"- 기간 최고가: ₩{max_p:,.0f}")
            lines.append(f"- 기간 최저가: ₩{min_p:,.0f}")
            # 최근 5일 종가
            recent = hist_data[name]["Close"].tail(5)
            recent_str = ", ".join(
                f"{d.strftime('%m/%d')} ₩{v:,.0f}" for d, v in zip(recent.index, recent.values)
            )
            lines.append(f"- 최근 5일 종가: {recent_str}")
        lines.append("")
    return "\n".join(lines)


if not selected_stocks:
    st.warning("사이드바에서 종목을 선택하세요.")
    st.stop()

with st.spinner("데이터 불러오는 중..."):
    selected_tickers = {k: STOCKS[k] for k in selected_stocks}
    hist_data, info_data = load_stock_data(
        tuple(sorted(selected_tickers.items())), selected_period
    )


# ── 1. 현재가 카드 ──────────────────────────────────────────
st.subheader("💰 현재가 요약")
cols = st.columns(min(len(selected_stocks), 5))
for i, name in enumerate(selected_stocks):
    col = cols[i % 5]
    with col:
        if name in hist_data and not hist_data[name].empty:
            hist = hist_data[name]
            prev_close = hist["Close"].iloc[-2] if len(hist) >= 2 else hist["Close"].iloc[-1]
            current = hist["Close"].iloc[-1]
            change = current - prev_close
            change_pct = (change / prev_close) * 100
            st.metric(
                label=name,
                value=f"₩{current:,.0f}",
                delta=f"{change:+.0f} ({change_pct:+.2f}%)",
            )
        else:
            st.metric(label=name, value="N/A")


st.markdown("---")

# ── 2. 주가 추이 차트 ────────────────────────────────────────
st.subheader("📊 주가 추이")

tab1, tab2 = st.tabs(["개별 차트", "비교 차트 (정규화)"])

with tab1:
    chart_cols = st.columns(2)
    for idx, name in enumerate(selected_stocks):
        with chart_cols[idx % 2]:
            if name in hist_data:
                hist = hist_data[name]
                fig = go.Figure()
                fig.add_trace(
                    go.Candlestick(
                        x=hist.index,
                        open=hist["Open"],
                        high=hist["High"],
                        low=hist["Low"],
                        close=hist["Close"],
                        name=name,
                        increasing_line_color="#FF4B4B",
                        decreasing_line_color="#1E90FF",
                    )
                )
                fig.update_layout(
                    title=name,
                    height=350,
                    xaxis_rangeslider_visible=False,
                    margin=dict(l=10, r=10, t=40, b=10),
                )
                st.plotly_chart(fig, use_container_width=True)
            else:
                st.warning(f"{name} 데이터 없음")

with tab2:
    fig2 = go.Figure()
    for name in selected_stocks:
        if name in hist_data:
            hist = hist_data[name]
            base = hist["Close"].iloc[0]
            normalized = (hist["Close"] / base) * 100
            fig2.add_trace(
                go.Scatter(x=hist.index, y=normalized, mode="lines", name=name)
            )
    fig2.add_hline(y=100, line_dash="dash", line_color="gray", opacity=0.5)
    fig2.update_layout(
        title="정규화 주가 비교 (기준: 100)",
        height=500,
        yaxis_title="정규화 가격",
        hovermode="x unified",
        margin=dict(l=10, r=10, t=50, b=10),
    )
    st.plotly_chart(fig2, use_container_width=True)


st.markdown("---")

# ── 3. 거래량 ────────────────────────────────────────────────
st.subheader("📦 거래량")
vol_cols = st.columns(2)
for idx, name in enumerate(selected_stocks):
    with vol_cols[idx % 2]:
        if name in hist_data:
            hist = hist_data[name]
            fig3 = px.bar(
                x=hist.index,
                y=hist["Volume"],
                title=f"{name} 거래량",
                labels={"x": "날짜", "y": "거래량"},
                color=hist["Volume"],
                color_continuous_scale="Blues",
            )
            fig3.update_layout(
                height=250,
                margin=dict(l=10, r=10, t=40, b=10),
                showlegend=False,
                coloraxis_showscale=False,
            )
            st.plotly_chart(fig3, use_container_width=True)


st.markdown("---")

# ── 4. 종목 정보 테이블 ──────────────────────────────────────
st.subheader("📋 종목 정보")
rows = []
for name in selected_stocks:
    info = info_data.get(name, {})
    rows.append(
        {
            "종목명": name,
            "티커": STOCKS[name],
            "현재가 (₩)": f"{info.get('현재가', 0):,.0f}" if info.get("현재가") else "N/A",
            "시가총액 (억)": f"{info.get('시가총액', 0) / 1e8:,.0f}" if info.get("시가총액") else "N/A",
            "52주 최고 (₩)": f"{info.get('52주 최고', 0):,.0f}" if info.get("52주 최고") else "N/A",
            "52주 최저 (₩)": f"{info.get('52주 최저', 0):,.0f}" if info.get("52주 최저") else "N/A",
        }
    )
df_info = pd.DataFrame(rows)
st.dataframe(df_info, use_container_width=True, hide_index=True)


st.markdown("---")

# ── 5. 원시 데이터 다운로드 ──────────────────────────────────
st.subheader("💾 데이터 다운로드")
dl_cols = st.columns(min(len(selected_stocks), 5))
for idx, name in enumerate(selected_stocks):
    if name in hist_data:
        csv = hist_data[name].to_csv(encoding="utf-8-sig")
        dl_cols[idx % 5].download_button(
            label=f"📥 {name}",
            data=csv,
            file_name=f"{name}_{selected_period}.csv",
            mime="text/csv",
        )


st.markdown("---")

# ── 6. OpenDart 공시 정보 ────────────────────────────────────
st.subheader("📢 기업 공시 정보 (OpenDart)")

if not dart_api_key:
    st.info("사이드바에 OpenDart API Key를 입력하면 공시 정보를 조회할 수 있습니다.")
else:
    dart_col1, dart_col2, dart_col3, dart_col4 = st.columns([2, 1, 1, 1])
    with dart_col1:
        dart_stock = st.selectbox("종목 선택", selected_stocks, key="dart_stock")
    with dart_col2:
        dart_pblntf = st.selectbox("공시 유형", list(DART_PBLNTF_TYPES.keys()), key="dart_pblntf")
    with dart_col3:
        dart_bgn = st.date_input("시작일", value=pd.Timestamp.now() - pd.DateOffset(months=3), key="dart_bgn")
    with dart_col4:
        dart_end = st.date_input("종료일", value=pd.Timestamp.now(), key="dart_end")

    dart_search_btn = st.button("🔍 공시 조회", key="dart_search", use_container_width=False)

    # 기업 개황 + 공시 목록
    if dart_search_btn:
        corp_code = CORP_CODES.get(dart_stock, "")
        if not corp_code:
            st.warning(f"{dart_stock}의 corp_code를 찾을 수 없습니다.")
        else:
            tab_disc, tab_info = st.tabs(["📋 공시 목록", "🏢 기업 개황"])

            with tab_disc:
                with st.spinner("공시 목록 조회 중..."):
                    disclosures = fetch_dart_disclosures(
                        corp_code,
                        dart_api_key,
                        dart_bgn.strftime("%Y%m%d"),
                        dart_end.strftime("%Y%m%d"),
                        pblntf_ty=DART_PBLNTF_TYPES[dart_pblntf],
                    )

                if disclosures:
                    st.caption(f"총 **{len(disclosures)}건** 공시 조회됨")
                    for item in disclosures:
                        rcept_no = item.get("rcept_no", "")
                        dart_url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
                        with st.container():
                            c1, c2 = st.columns([5, 1])
                            with c1:
                                st.markdown(f"**{item.get('report_nm', '')}**")
                                st.caption(
                                    f"📅 {item.get('rcept_dt', '')} &nbsp;|&nbsp; "
                                    f"🏢 {item.get('corp_name', '')} &nbsp;|&nbsp; "
                                    f"👤 {item.get('flr_nm', '')}"
                                )
                            with c2:
                                st.link_button("보기 →", dart_url, use_container_width=True)
                            st.divider()
                else:
                    st.info("해당 기간에 조회된 공시가 없습니다.")

            with tab_info:
                with st.spinner("기업 개황 조회 중..."):
                    company_info = fetch_dart_company_info(corp_code, dart_api_key)

                if company_info:
                    info_items = {
                        "회사명": company_info.get("corp_name"),
                        "영문명": company_info.get("corp_name_eng"),
                        "종목코드": company_info.get("stock_code"),
                        "대표이사": company_info.get("ceo_nm"),
                        "법인구분": company_info.get("corp_cls"),
                        "법인등록번호": company_info.get("jurir_no"),
                        "사업자등록번호": company_info.get("bizr_no"),
                        "주소": company_info.get("adres"),
                        "홈페이지": company_info.get("hm_url"),
                        "IR 홈페이지": company_info.get("ir_url"),
                        "전화번호": company_info.get("phn_no"),
                        "팩스번호": company_info.get("fax_no"),
                        "업종코드": company_info.get("induty_code"),
                        "설립일": company_info.get("est_dt"),
                        "결산월": company_info.get("acc_mt"),
                    }
                    df_info_dart = pd.DataFrame(
                        [(k, v) for k, v in info_items.items() if v],
                        columns=["항목", "내용"]
                    )
                    st.dataframe(df_info_dart, use_container_width=True, hide_index=True)
                else:
                    st.info("기업 개황 정보를 불러올 수 없습니다.")

st.markdown("---")

# ── 7. 기업 뉴스 ─────────────────────────────────────────────
st.subheader("📰 기업 관련 뉴스")

news_stock = st.selectbox(
    "뉴스를 볼 종목 선택",
    selected_stocks,
    key="news_stock_select",
)

if news_stock:
    with st.spinner(f"{news_stock} 뉴스 수집 중..."):
        news_items = fetch_news(news_stock, STOCKS[news_stock], max_items=8)

    if news_items:
        for item in news_items:
            with st.container():
                col_info, col_link = st.columns([5, 1])
                with col_info:
                    st.markdown(f"**{item['title']}**")
                    meta_parts = []
                    if item["source"]:
                        meta_parts.append(f"🗞 {item['source']}")
                    if item["published"]:
                        meta_parts.append(f"🕒 {item['published']}")
                    if meta_parts:
                        st.caption(" &nbsp;|&nbsp; ".join(meta_parts))
                with col_link:
                    if item["link"]:
                        st.link_button("기사 보기 →", item["link"], use_container_width=True)
                st.divider()
    else:
        st.info("수집된 뉴스가 없습니다. 잠시 후 다시 시도해주세요.")

st.markdown("---")

# ── 8. 보고서 작성 & 이메일 발송 ────────────────────────────
GPT_MODEL_REPORT = "gpt-4o-mini"

st.subheader("📧 AI 보고서 작성 & 이메일 발송")
st.caption("주식 데이터와 최신 뉴스를 기반으로 AI가 보고서를 작성하고 이메일로 발송합니다.")

with st.expander("✉️ 이메일 설정 & 보고서 발송", expanded=True):
    col1, col2 = st.columns(2)
    with col1:
        smtp_sender = st.text_input(
            "발신 이메일 (Gmail)",
            placeholder="yourname@gmail.com",
            key="smtp_sender",
        )
        smtp_password = st.text_input(
            "앱 비밀번호",
            type="password",
            placeholder="Gmail 앱 비밀번호 16자리",
            key="smtp_password",
            help="Gmail → 계정 설정 → 보안 → 2단계 인증 → 앱 비밀번호 생성",
        )
    with col2:
        smtp_receiver = st.text_input(
            "수신 이메일",
            placeholder="receiver@example.com",
            key="smtp_receiver",
        )
        report_stocks = st.multiselect(
            "보고서에 포함할 종목",
            selected_stocks,
            default=selected_stocks[:3] if len(selected_stocks) >= 3 else selected_stocks,
            key="report_stocks",
        )

    generate_btn = st.button("📝 보고서 생성", use_container_width=True, type="secondary")

    # 보고서 생성
    if generate_btn:
        if not api_key:
            st.warning("사이드바에 OpenAI API Key를 먼저 입력해주세요.")
        elif not report_stocks:
            st.warning("보고서에 포함할 종목을 선택해주세요.")
        else:
            with st.spinner("AI가 보고서를 작성 중입니다..."):
                # 보고서용 주식 컨텍스트
                report_stock_ctx = build_stock_context(
                    {k: v for k, v in hist_data.items() if k in report_stocks},
                    {k: v for k, v in info_data.items() if k in report_stocks},
                    selected_period_label,
                )
                # 보고서용 뉴스 컨텍스트
                report_news_lines = ["## 최근 기업 뉴스"]
                for name in report_stocks:
                    items = fetch_news(name, STOCKS[name], max_items=4)
                    if items:
                        report_news_lines.append(f"\n### {name}")
                        for i, item in enumerate(items, 1):
                            pub = f" ({item['published']})" if item["published"] else ""
                            report_news_lines.append(f"{i}. {item['title']}{pub}")
                report_news_ctx = "\n".join(report_news_lines)

                today_str = datetime.now().strftime("%Y년 %m월 %d일")
                report_prompt = f"""당신은 전문 주식 애널리스트입니다.
아래 주식 데이터와 최신 뉴스를 분석하여 {today_str} 기준 투자 분석 보고서를 한국어로 작성하세요.

보고서 형식:
1. 요약 (3줄 이내)
2. 종목별 현황 분석 (현재가, 수익률, 주요 이슈)
3. 최신 뉴스 동향 및 시사점
4. 종합 의견 (투자 권유 없이 데이터 기반 객관적 분석)

{report_stock_ctx}

{report_news_ctx}"""

                try:
                    client = OpenAI(api_key=api_key)
                    response = client.chat.completions.create(
                        model=GPT_MODEL_REPORT,
                        messages=[{"role": "user", "content": report_prompt}],
                        temperature=0.4,
                    )
                    report_text = response.choices[0].message.content
                    st.session_state.generated_report = report_text
                    st.session_state.report_date = today_str
                except Exception as e:
                    st.error(f"보고서 생성 오류: {e}")

    # 생성된 보고서 표시
    if st.session_state.get("generated_report"):
        st.markdown("---")
        st.markdown(f"### 📋 생성된 보고서 ({st.session_state.get('report_date', '')})")
        st.markdown(st.session_state.generated_report)

        # 이메일 발송 버튼
        st.markdown("")
        send_btn = st.button("📨 이메일로 발송", use_container_width=True, type="primary")
        if send_btn:
            if not smtp_sender or not smtp_password or not smtp_receiver:
                st.warning("발신 이메일, 앱 비밀번호, 수신 이메일을 모두 입력해주세요.")
            else:
                with st.spinner("이메일 발송 중..."):
                    try:
                        report_date = st.session_state.get("report_date", datetime.now().strftime("%Y-%m-%d"))
                        subject = f"[AI 주식 분석 보고서] {report_date} - {', '.join(report_stocks[:3])}"

                        # HTML 이메일 본문
                        html_body = f"""
<html><body style="font-family: 'Malgun Gothic', sans-serif; max-width:800px; margin:auto; padding:20px;">
  <h2 style="color:#1f4e79; border-bottom:2px solid #1f4e79; padding-bottom:8px;">
    📈 AI 주식 분석 보고서
  </h2>
  <p style="color:#666; font-size:13px;">발행일: {report_date} &nbsp;|&nbsp; 분석 종목: {', '.join(report_stocks)}</p>
  <div style="background:#f8f9fa; border-left:4px solid #1f4e79; padding:16px; margin:16px 0; white-space:pre-wrap; line-height:1.8;">
{st.session_state.generated_report}
  </div>
  <p style="color:#999; font-size:11px; border-top:1px solid #eee; padding-top:10px;">
    본 보고서는 AI가 자동 생성한 참고용 자료입니다. 투자 결정의 최종 책임은 투자자 본인에게 있습니다.
  </p>
</body></html>"""

                        msg = MIMEMultipart("alternative")
                        msg["Subject"] = subject
                        msg["From"] = smtp_sender
                        msg["To"] = smtp_receiver
                        msg.attach(MIMEText(st.session_state.generated_report, "plain", "utf-8"))
                        msg.attach(MIMEText(html_body, "html", "utf-8"))

                        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                            server.login(smtp_sender, smtp_password)
                            server.sendmail(smtp_sender, smtp_receiver, msg.as_string())

                        st.success(f"✅ **{smtp_receiver}** 로 보고서가 발송되었습니다!")
                    except smtplib.SMTPAuthenticationError:
                        st.error("인증 오류: Gmail 앱 비밀번호를 확인해주세요. (일반 비밀번호가 아닌 앱 비밀번호 필요)")
                    except Exception as e:
                        st.error(f"발송 오류: {e}")

st.markdown("---")

# ── 9. GPT 챗봇 ─────────────────────────────────────────────
GPT_MODEL = "gpt-4o-mini"

st.subheader("🤖 AI 주식 분석 챗봇")
st.caption(f"주식 데이터 · 최신 뉴스 · PDF 기반으로 **{GPT_MODEL}** 이 답변합니다.")

if not api_key:
    st.info("왼쪽 사이드바에 OpenAI API Key를 입력하면 챗봇이 활성화됩니다.")
else:
    if "chat_messages" not in st.session_state:
        st.session_state.chat_messages = []

    # 시스템 프롬프트 구성 (주식 데이터 + 뉴스 + PDF)
    stock_context = build_stock_context(hist_data, info_data, selected_period_label)

    # 뉴스 컨텍스트: 선택된 모든 종목 뉴스 수집
    news_section = ""
    with st.spinner("뉴스 데이터 로딩 중..."):
        all_news_lines = ["\n\n## 최근 기업 뉴스"]
        for name in selected_stocks:
            items = fetch_news(name, STOCKS[name], max_items=5)
            if items:
                all_news_lines.append(f"\n### {name} 관련 뉴스")
                for i, item in enumerate(items, 1):
                    pub = f" ({item['published']})" if item["published"] else ""
                    src = f" [{item['source']}]" if item["source"] else ""
                    all_news_lines.append(f"{i}. {item['title']}{src}{pub}")
        if len(all_news_lines) > 1:
            news_section = "\n".join(all_news_lines)

    pdf_section = ""
    if st.session_state.pdf_text:
        pdf_trimmed = st.session_state.pdf_text[:12000]
        if len(st.session_state.pdf_text) > 12000:
            pdf_trimmed += "\n\n[... 내용이 길어 일부 생략됨 ...]"
        pdf_section = f"\n\n## 업로드된 PDF 문서 내용\n{pdf_trimmed}"

    context_parts = []
    if news_section:
        context_parts.append("최신 뉴스")
    if pdf_section:
        context_parts.append("PDF 문서")
    extra = ("와 " + ", ".join(context_parts)) if context_parts else ""

    SYSTEM_PROMPT = (
        "당신은 한국 주식 시장 전문 AI 애널리스트입니다. "
        f"아래 제공된 실시간 주식 데이터{extra}를 기반으로 명확하고 친절하게 한국어로 답변하세요. "
        "투자 권유는 하지 않으며 데이터 기반의 객관적인 분석만 제공합니다.\n\n"
        + stock_context + news_section + pdf_section
    )

    # 예시 질문 + 초기화 버튼
    example_questions = [
        "현재 가장 많이 오른 종목은?",
        "삼성전자 최근 주가 흐름을 분석해줘",
        "기간 수익률이 가장 좋은 종목은?",
        "52주 최고가에 가장 근접한 종목은?",
        "레인보우로보틱스 주가 분석해줘",
        "PDF 내용을 요약해줘",
        "PDF 내용과 주식 데이터를 연관지어 분석해줘",
        "최근 뉴스 흐름을 바탕으로 주목할 종목은?",
    ]
    col_ex, col_btn, col_clear = st.columns([3, 1, 1])
    with col_ex:
        chosen = st.selectbox("예시 질문 선택", ["— 직접 입력 —"] + example_questions, label_visibility="collapsed")
    with col_btn:
        send_example = st.button("전송", use_container_width=True)
    with col_clear:
        if st.button("🗑️ 초기화", use_container_width=True):
            st.session_state.chat_messages = []
            st.rerun()

    # 대화 기록 출력
    for msg in st.session_state.chat_messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    # 입력 처리
    user_input = st.chat_input("주식에 대해 무엇이든 물어보세요...")
    if send_example and chosen != "— 직접 입력 —":
        user_input = chosen

    if user_input:
        st.session_state.chat_messages.append({"role": "user", "content": user_input})
        with st.chat_message("user"):
            st.markdown(user_input)

        with st.chat_message("assistant"):
            try:
                client = OpenAI(api_key=api_key)
                messages = [{"role": "system", "content": SYSTEM_PROMPT}]
                messages += st.session_state.chat_messages[-20:]
                response = client.chat.completions.create(
                    model=GPT_MODEL,
                    messages=messages,
                    temperature=0.5,
                    stream=True,
                )
                full_response = ""
                placeholder = st.empty()
                for chunk in response:
                    delta = chunk.choices[0].delta.content or ""
                    full_response += delta
                    placeholder.markdown(full_response + "▌")
                placeholder.markdown(full_response)
                st.session_state.chat_messages.append(
                    {"role": "assistant", "content": full_response}
                )
            except Exception as e:
                err_msg = f"오류: {e}"
                st.error(err_msg)
                st.session_state.chat_messages.append(
                    {"role": "assistant", "content": err_msg}
                )
