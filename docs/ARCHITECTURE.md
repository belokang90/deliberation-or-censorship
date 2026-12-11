# 웹 구조와 자료 연결

## 구성

이 사이트는 HTML과 CSS 및 JavaScript로 만든 정적 웹사이트입니다. GitHub Pages에서 공개합니다. 브라우저가 필요한 자료를 읽어 화면을 구성합니다.

```text
final.html
  ├─ versions/v9.html                 기본 기록
  ├─ versions/v29-patch.json          화면과 기능 구성
  ├─ versions/v49-readable-decisions.json  의결자료 열람 내용
  ├─ versions/v52-broadcast-audit.json     방송 원본 확인 정보
  ├─ originals/ · archive/            PDF와 방송 관련 이미지
  └─ v15-hero.webp                     메인 화면 이미지
```

`final.html`은 기본 자료와 화면 구성 파일을 읽은 뒤 추가된 변경 내용을 적용합니다. 이 과정이 끝나면 실제 웹 화면을 표시합니다. 자료 읽기에 실패하면 기존 기록인 `index.html`로 이동할 수 있는 안내가 나옵니다.

## 주요 파일

- `index.html`: 기존 법정제재 기록. 분석 코드의 기본 입력 파일이기도 합니다.
- `broadcast-audit.html`: 별도 방송 원본 확인 페이지입니다.
- `analysis/`: Python 분석 코드와 CSV 결과입니다.
- `history/`: 이전 화면과 검토용 파일입니다.
- `versions/`: 실행 자료와 자료별 검증 기록입니다.
- `transfer/v9/`: 과거 HTML 전송 및 복구에 사용한 파일입니다.

## 브랜치와 공개 주소

`main`은 공개 웹 배포용 브랜치입니다. `auto`에도 최신 완성본과 이전 버전을 보관합니다. 현재 두 브랜치의 완성본 파일은 동일합니다. 공개 배포는 [main의 배포 설정](https://github.com/belokang90/deliberation-or-censorship/blob/main/.github/workflows/publish-auto-preview.yml)에서 관리합니다.

- 최신 주소: https://belokang90.github.io/deliberation-or-censorship/final.html
- 기존 `complete.html` 및 `v93-auto.html` 공개 주소는 배포 시 최신 완성본으로 유지합니다.
- 이전 공개 주소와 history 폴더의 열람 경로는 기존 배포 설정을 따릅니다.

웹 기능을 수정할 때 데이터와 이미지 파일의 상대 경로를 함께 확인합니다. HTML 하나만 따로 내려받으면 연결 자료를 읽지 못할 수 있습니다.
