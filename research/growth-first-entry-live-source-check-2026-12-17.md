# 첫 매수 관측 기록: 실제 자료 확인

2026-12-17 읽기 전용 재현. 과거 게시본을 변경하거나 주문·모의 체결을 만들지 않았다.

- [12월 15일 게시본](https://github.com/seungyeongKim/growth-stock-dashboard/blob/1933aa4c23268d94ac27d7cf4ddf2455de9acabe/data/daily-valuation-review.json)에서 파미셀 검토 기준 2,400원, 정규장 종가 9,280원을 고정했다. [다음날 게시본](https://github.com/seungyeongKim/growth-stock-dashboard/blob/516f97e83074e883c7806ca079efbde00258ee19/data/daily-valuation-review.json)과 같은 날짜인 12월 16일의 정규장 시가 9,190원을 다움·Yahoo 두 곳에서 확인했다. 상장주식 수 60,004,014주는 이틀 동안 같았고, 결과는 `openAboveCeiling`이다. 이 사례는 가격 기준 이하 신호가 아니다. [다음 금융](https://finance.daum.net/quotes/A005690) · [Yahoo Finance](https://finance.yahoo.com/quote/005690.KS/history/)
- 같은 날 KODEX 200(069500) 시가 75,980원과 KODEX 코스닥150(229200) 시가 11,620원을 Npay·Yahoo에서 대조했다. 두 출처 사이에 시가·고가·저가·종가·거래량이 각각 일치했다. 파미셀 비교에는 코스피 쪽만 사용했다. [KODEX 200 Npay](https://m.stock.naver.com/domestic/stock/069500/price) · [Yahoo](https://finance.yahoo.com/quote/069500.KS/history/) · [코스닥150 Npay](https://m.stock.naver.com/domestic/stock/229200/price) · [Yahoo](https://finance.yahoo.com/quote/229200.KS/history/)
- 이 재현은 정규장 시가와 검토 상한을 정확히 연결할 수 있는지만 입증한다. 다음 날 매수가 이루어졌다거나 장기 수익률 비교가 끝났다는 의미가 아니다.

당시 업종 자료는 여전히 미확보다. [OpenDART 기업개황](https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019002)은 업종코드를 반환하지만 요청에 기준일이 없다. 현재 업종을 과거 업종으로 소급 적용하지 않는다.
