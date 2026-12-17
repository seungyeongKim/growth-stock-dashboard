# 날짜별 업종 증거

주간 시장 스캔이 실제로 읽은 [KRX KIND 상장법인목록](https://kind.krx.co.kr/corpgeneral/corpList.do?method=loadInitPage&scrnmode=1)의 코스피·코스닥 업종을 `YYYY-MM-DD.json`에 한 번만 보관한다. 예약 예정일이나 정규장 날짜가 아니라 한국 시각으로 실제 KIND 조회를 마친 날짜다. 두 시장이 모두 확인되고 시장마다 업종 표기율이 95% 이상일 때만 남긴다. 각 행은 `종목코드: [시장, KIND 업종 또는 null, OpenDART 고유번호 또는 null]`이다. 금융업 등 전략에서 제외하는 상장사도 이 증거 목록에는 남긴다. 대표자·제품 정보 등은 저장하지 않는다.

보관본은 당시 관측한 분류다. 현재 업종을 과거 기준일로 소급하지 않으며, 조회 실패·시세 목록 대체·수집 중 날짜 변경 시 해당 기준일의 증거를 만들어내지 않는다. 종목코드, OpenDART 고유번호, 시장이 모두 일치하는 자료만 과거 비교에 쓴다. 현재 [OpenDART 기업개황](https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019002) 업종코드는 날짜 인자를 받지 않아 과거용 대체 자료가 아니다.

과거 코호트를 다시 비교할 때 `scripts/compare_growth_selection_matched.py`에 `--industry-archives research/growth-industry-snapshots`를 주면 코호트 기준일과 같은 날짜의 보관본만 사용한다. 없는 경우 자료 부족으로 집계하고 후보 수나 성공률을 만들어내지 않는다. 이 기능은 연구 전용이며 매수 기준이나 주문을 바꾸지 않는다.

기존 [2016·2019·2021년 공시 코호트](https://github.com/seungyeongKim/growth-stock-dashboard/actions/runs/45557103694)를 엄격 모드로 재현했다. 기준일은 각각 11월 20일이다. 날짜가 일치하는 업종 증거가 없어 374·371·375건(총 1,120건) 모두 업종 비교에서 제외됐다. 공시로 확인한 성장 성공 238건은 유지되지만, 엄격한 비교 표본은 0건이고 세 방식의 성공률은 미산출이다. 과거 탐색적 검증과 구분한다.
