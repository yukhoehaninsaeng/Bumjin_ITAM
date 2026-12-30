# BUMJIN IT 통합 ITAM · ITSM 플랫폼 — 운영·인수인계·사용자 완전 매뉴얼

> **후임자 필독 문서**: 이 문서는 `platform/`에 구축된 **범진 통합 IT 자산관리(ITAM) · IT 서비스관리(ITSM) 플랫폼**의 전체 기능, 화면별 사용법, 실시간 알림 구조, 코드 구조, 그리고 **Synology NAS Docker 운영·파일 반영·재빌드·재시작·장애 대응**까지 한 번에 파악할 수 있도록 작성된 최종 운영 매뉴얼입니다.  
> *(구버전 Excel 기반 컨테이너(`bumjin-itam`, 1880 포트) 관련 내용은 루트 [README.md](../README.md)를 참고하세요.)*

---

## 목차

1. [운영 환경 한눈에 보기](#1-운영-환경-한눈에-보기)
2. [역할 및 접근 권한 체계](#2-역할-및-접근-권한-체계)
3. [직원 포털 (`/portal`) 사용 매뉴얼](#3-직원-포털-portal-사용-매뉴얼)
4. [관리자 워크스페이스 (`/admin`) 사용 매뉴얼](#4-관리자-워크스페이스-admin-사용-매뉴얼)
5. [실시간 알림 시스템 (PC 알림 앱 · 브라우저 · 메일)](#5-실시간-알림-시스템-pc-알림-앱--브라우저--메일)
6. [ITSM 업무 프로세스 흐름도](#6-itsm-업무-프로세스-흐름도)
7. [코드 구조 및 주요 파일 안내 (수정 시 어디를 볼까?)](#7-코드-구조-및-주요-파일-안내-수정-시-어디를-볼까)
8. [NAS 배포 · 코드 반영 · 재빌드 · 재시작 절차](#8-nas-배포--코드-반영--재빌드--재시작-절차)
9. [운영 관리 명령어 (계정 생성 · 백업 · 로그 · 점검)](#9-운영-관리-명령어-계정-생성--백업--로그--점검)
10. [자주 발생하는 문제 및 장애 대응 (FAQ)](#10-자주-발생하는-문제-및-장애-대응-faq)
11. [로컬 PC 개발 실행 및 자동 테스트 방법](#11-로컬-pc-개발-실행-및-자동-테스트-방법)

---

## 1. 운영 환경 한눈에 보기

| 항목 | 운영 설정 값 / 위치 |
| :--- | :--- |
| **서비스 접속 주소** | `http://10.10.30.220:1881` (사내망 접속) |
| **NAS 서버 (SSH)** | `gmmaster@10.10.30.220` |
| **NAS 프로젝트 경로** | `/volume2/docker/Bumjin_ITAM-main` |
| **NAS 환경변수 파일** | `/volume2/docker/itam-platform.env` *(보안 파일, `chmod 600`)* |
| **Docker Compose 파일** | `compose.platform.yml` *(구버전 `docker-compose.yml`과 완전 분리)* |
| **NAS Docker 버전** | Docker `20.10.3` / **`docker-compose` v1 (`1.28.5`, 하이픈 필수)** |
| **컨테이너 구성** | `web` (Django 5.2 LTS + Gunicorn + WhiteNoise, 포트 `1881 -> 8000`) |
| **데이터베이스** | 외부 PostgreSQL (Supabase Pooler, `platform/config/settings.py` 설정, SSL 필수) |
| **LDAP 디렉터리** | 사내 Synology LDAP (`ldap.bumjin.local` → `10.10.30.220`, 포트 `636` 또는 `389`) |
| **로컬 개발 PC 경로** | `C:\Users\BJE\Desktop\AI_PJT\Bumjin_ITAM-main\platform` |
| **기술 스택** | Python 3.12 · Django 5.2 LTS · DRF · Vanilla JS SPA (`workspace.js`, `itsm_workspace.js`) |

> **중요**: 구버전 앱(`bumjin-itam`, `1880` 포트)과 본 플랫폼(`1881` 포트)은 컨테이너·포트·데이터가 완전히 분리되어 있습니다.

---

## 2. 역할 및 접근 권한 체계

권한은 `RoleGrant` 테이블에서 **전역(`GLOBAL`)** 또는 **법인(`COMPANY`)** 범위로 부여합니다. 한 사용자가 여러 역할을 동시에 가질 수 있으며, 일반 직원(`Employee`) 계정이 연결되어 있으면 좌측 하단 링크로 **관리자 영역 ↔ 직원 포털**을 자유롭게 오갈 수 있습니다.

### 2.1 역할별 권한표

| 구분 | 접근 경로 | 주요 가능 업무 |
| :--- | :--- | :--- |
| **비로그인** | `/login`, `/a/<asset_uuid>`, `/password-recovery` | 로그인, 자산 QR 스티커 공개 정보 조회, 비밀번호 자가 복구 |
| **일반 직원** (`Employee`) | `/portal/*` | 내 보유 자산 조회, 지원 요청 등록, 서비스 카탈로그 신청, 채팅형 처리 확인, 공지·도움말 열람, 내 NAS/VPN 계정 확인 |
| **IT 지원 담당자** (`support_agent`) | `/admin/tickets`, `/admin/ticket-report`, `/admin/catalog`, `/admin/problems`, `/admin/changes` | 티켓 인수·처리·해결·종료, 공개 채팅/내부 메모, 카탈로그·라우팅·매크로 관리, 결재 승인/반려, 하위 작업 관리, 문제·변경 관리, KB 도움말 변환 |
| **자산 관리자** (`asset_manager`) | `/admin`, `/admin/assets`, `/admin/asset-analysis`, `/admin/maintenance` | 자산 등록/수정/배정/수거(반납), QR 라벨 PDF 출력, Excel 내보내기, 퇴사자 미수거 자산 점검, 유지보수 계약 관리 |
| **조직 관리자** (`organization_manager`) | `/admin/organizations` | 법인·부서 추가/수정/삭제, 사용자 정보·재직 상태(재직/휴직/퇴사) 관리 및 LDAP 반영 |
| **시스템 관리자** (`system_admin`) | `/admin/directory`, `/admin/settings` | LDAP/SMTP/운영 설정, LDAP 조직·사용자 일괄 가져오기, 공지·도움말 작성/보관/삭제, 권한 부여(`RoleGrant`), VPN·NAS 계정/임대 관리 |

### 2.2 기본 법인 목록 및 표시 순서
모든 화면(자산·티켓·조직·카탈로그·게시판)의 법인 선택 드롭다운은 아래 기본 법인 순서를 따릅니다.

```
BJE → BJC → BJM → BJIA → BJV → BEI → BJAM → HBJ → 기타
```

---

## 3. 직원 포털 (`/portal`) 사용 매뉴얼

* **좌측 상단 `BUMJIN` 로고**: 어느 화면에서든 클릭하면 홈(`/portal` 또는 `/admin`)으로 즉시 이동합니다.
* **홈 (`/portal`)**: 최신 공지사항, 자주 찾는 도움말, 내 보유 자산 카드, 진행 중 요청, 종료된 요청을 한눈에 확인합니다.
* **지원 요청 등록 (`＋ 지원 요청`)**:
  * 제목, 본문, 요청 유형(`장애`/`서비스 요청`/`문의`), 분류(`SW`/`HW`/`NW`/`GW`/`SAP`/`DOC`/`VPN`/`ETC`), 내 자산 연결, 파일·이미지 첨부(`Ctrl+V` 캡처 붙여넣기 및 드래그 앤 드롭, 최대 5개·파일당 20MB).
  * **접수 전 도움말 자동 추천 (KB Deflection)**: 제목/분류 입력 시 관련 도움말(`HELP`)을 자동으로 추천합니다.
* **서비스 카탈로그 (`/portal/catalog`)**:
  * 표준 요청 항목(예: 신규 노트북 지급, SW 라이선스 신청 등)을 선택해 지정된 입력 필드를 작성하여 신청합니다.
  * 승인 단계가 설정된 항목은 요청 상세 우측 사이드바에서 결재 진행 상태를 실시간 확인할 수 있습니다.
* **내 요청 / 종료된 요청 (`/portal/requests`)**:
  * 담당자와 실시간 대화(채팅형 타임라인) 및 캡처 이미지 첨부.
  * 담당자가 `해결(RESOLVED)` 처리하면 직원이 내용을 확인 후 **종료(확인 완료)** 또는 **재개**할 수 있습니다.
* **공지 · 도움말 (`/portal/knowledge`)**:
  * 공지사항(`NOTICE`)과 자주 찾는 도움말(`HELP`) 열람, 검색, 본문 이미지 확인, **최대 100MB 일반 첨부파일** 다운로드.
* **내 자산 (`/portal/assets`)**: 본인에게 배정된 PC·모니터 목록 및 상세 사양 확인, 해당 자산 바로 문제 신고.
* **NAS 계정 · VPN (`/portal/account`)**: 본인의 디렉터리 계정 및 VPN/그룹 권한 임대 현황 확인.

---

## 4. 관리자 워크스페이스 (`/admin`) 사용 매뉴얼

### 4.1 자산 관리 (ITAM)
* **자산 현황 · 통합 현황 (`/admin`)**: 법인·지원팀 범위의 미처리/지연 티켓 및 자산 요약 대시보드.
* **자산 목록 (`/admin/assets`)**:
  * 법인·분류(`PC`/`모니터`)·상태(`사용 중`/`보관`/`수리`/`폐기`) 필터 및 검색.
  * 자산 등록·수정, 직원 배정/반납(보관 전환), 40×40mm QR 라벨 PDF 일괄 출력, Excel 내보내기.
* **분석 및 점검 (`/admin/asset-analysis`)**:
  * **퇴사자 미수거 자산 알림**: 사용자가 `퇴사` 처리되었는데 아직 보유(사용 중) 중인 자산이 있으면 상단 경고 박스에 자동 표시됩니다. 해당 목록에서 **원클릭 수거(반납/보관)** 처리하면 알림에서 즉시 사라집니다.
  * 자산 노후도, 등급, 누락 정보 점검 리포트 제공.
* **전산 유지보수 (`/admin/maintenance`)**: 유지보수 계약, 연도별 비용, 만료 예정 계약 관리.

### 4.2 티켓 관리 (`/admin/tickets`, `/admin/ticket-report`)
* **큐 필터**: 전체 미종료(`open`), 내 담당(`mine`), 미배정(`unassigned`), 기한 초과(`overdue`), 답변 대기(`waiting`), 처리 중(`progress`), 완료(`done`).
* **상태 흐름**: `접수(NEW)` → `처리 중(IN_PROGRESS)` / `요청자 답변 대기` / `외부 업체 대기` → `해결(RESOLVED)` → `종료(CLOSED)` (또는 `취소`).
* **티켓 상세 기능**:
  * **공개 채팅 / 내부 메모 전환**: 요청자에게 보이는 답변과 IT 담당자 전용 내부 메모 분리.
  * **답변 템플릿(매크로)**: 채팅 입력창 상단 드롭다운에서 자주 쓰는 문구를 1클릭 삽입.
  * **다단계 승인 (`TicketApproval`)**: 카탈로그 요청의 1차/2차 결재를 순서대로 승인 또는 반려(사유 입력).
  * **하위 작업 (`TicketSubTask`)**: 티켓 내 체크리스트 추가·완료·삭제.
  * **KB 도움말 초안 변환**: 해결된 티켓을 버튼 한 번으로 도움말 초안(`DRAFT`)으로 변환.
* **티켓 처리 현황 · 통계 (`/admin/ticket-report`)**: 기간·법인·유형·담당자별 처리 통계 및 Excel 내보내기.

### 4.3 서비스 카탈로그 · 자동화 (`/admin/catalog`)
세 섹션 모두 **추가 · 수정 · 활성/비활성 · 삭제**를 지원합니다.

1. **서비스 카탈로그 (`ServiceCatalogItem`)**
   * 코드, 서비스명, 설명, 분류, 입력 필드 JSON(`form_schema`), 승인 단계 JSON(`approval_steps`) 관리.
   * 삭제 시 기존에 접수된 티켓 내역은 안전하게 유지됩니다(`SET_NULL`).
   * **입력 필드 JSON 예시**:
     ```json
     [
       {"name": "spec", "label": "희망 사양", "options": ["표준 사무용", "개발자 고사양"], "required": true},
       {"name": "reason", "label": "지급 사유", "required": true},
       {"name": "due_date", "label": "희망 수령일", "required": false}
     ]
     ```
   * **승인 단계 JSON 예시**:
     ```json
     [
       {"step_order": 1, "name": "1차 지원팀 검토", "approver_role": "support_agent"},
       {"step_order": 2, "name": "2차 시스템 최종 승인", "approver_role": "system_admin"}
     ]
     ```
2. **자동 라우팅 규칙 (`RoutingRule`)**
   * 티켓 접수 시 분류 코드·키워드(제목/본문 포함)를 평가 순서(`priority_order`)대로 검사해 우선순위·담당 팀·담당자를 자동 배정.
3. **답변 템플릿 · 매크로 (`CannedResponse`)**
   * 티켓 상세 채팅창에서 불러다 쓰는 표준 응답 문구 관리.

### 4.4 문제 관리 (`/admin/problems`) · 변경 관리 (`/admin/changes`)
* **문제 관리 (`PRB-000001`)**: 반복 장애 티켓을 묶어 근본 원인(RCA)과 임시 우회 방법(Workaround)을 기록 (`OPEN → INVESTIGATING → KNOWN_ERROR → RESOLVED → CLOSED`).
* **변경 관리 (`CHG-000001`)**: 작업 계획·롤백 계획·CAB 승인·작업 일정을 관리 (`DRAFT → PENDING_CAB → APPROVED → SCHEDULED → IMPLEMENTING → COMPLETED / FAILED / ROLLED_BACK`). 동일 법인의 확정 작업과 시간이 겹치면 **일정 충돌 경고**를 자동 표시합니다.

### 4.5 사용자 · 조직 관리 (`/admin/organizations`)
* **법인 / 부서 관리**: 좌측 조직도에서 법인 추가·수정·삭제 및 하위 부서 추가·수정·삭제 가능.
* **사용자 정보 수정 & LDAP 연동**:
  * 이름, 이메일, 소속 부서, **재직 상태(`재직` / `휴직` / `퇴사`)** 를 수정하고 `LDAP 반영` 시 사내 Synology LDAP에도 동기화됩니다.
  * 상태를 **`퇴사`** 로 변경하면:
    1. 플랫폼 로그인 계정(`User.is_active = False`)이 즉시 차단됩니다.
    2. LDAP 쓰기가 활성화된 경우 Synology LDAP 계정도 비활성화(`shadowExpire=1`, `loginShell=/sbin/nologin`)됩니다.
    3. 해당 직원에게 배정된 자산이 있으면 **`분석 및 점검`** 메뉴에 **미수거 자산**으로 자동 표시됩니다.

### 4.6 관리자 설정 (`/admin/settings`)
* **LDAP 연결**:
  * 호스트(`ldap.bumjin.local`), 포트(`636` LDAPS 또는 `389` 평문 LDAP), Base DN(`dc=ldap,dc=bumjin,dc=local`), Bind DN(`uid=root,cn=users,dc=ldap,dc=bumjin,dc=local`), `TLS 인증서 검증`(자체 서명 인증서인 사내 NAS는 `끄기`), `NAS 부서 쓰기 사용`.
  * **`LDAP에서 조직·사용자 일괄 가져오기`**: Synology LDAP의 전체 사용자와 부서(`ou`)를 한 번에 가져와 기존 직원 매핑·신규 계정 생성을 수행합니다.
* **메일(SMTP) 설정**:
  * 사내 SMTP 서버 주소·포트(포트 `25` 익명 릴레이 및 TLS/SSL 인증 모두 지원), 공통 발신자 표시명(`FROM_NAME`), 발신 주소(`FROM_EMAIL`), 알림 수신 공통 이메일(`NOTIFY_EMAILS`, 쉼표 구분).
* **공지 · 도움말 관리**:
  * 새 글 작성 시 기본 상태는 **`게시(PUBLISHED)`** 로 설정됩니다.
  * 이미지 최대 5장(장당 5MB), 일반 첨부파일 최대 10개(**파일당 100MB**, PDF·Office·한글·압축파일 등).
  * **`보관`** 처리한 글은 하단의 **`📦 보관된 게시글`** 박스로 분리되며, 여기서 **`다시 게시`**(복구) 또는 **`삭제`**(영구 삭제)할 수 있습니다.
* **권한 관리**: 사용자별 `GLOBAL` 또는 특정 법인 권한 부여/회수.

---

## 5. 실시간 알림 시스템 (PC 알림 앱 · 브라우저 · 메일)

사내 접속 주소가 HTTP(`http://10.10.30.220:1881`)인 환경에서도 카카오톡처럼 PC 바탕화면에 알림이 뜨도록 **3중 알림 구조**를 제공합니다.

### 5.1 알림 발생 조건표

| 이벤트 | 직원 포털 (요청자) | 운영자 (관리자) | 이메일(SMTP) |
| :--- | :---: | :---: | :---: |
| **새 티켓 접수** | — | ✅ | ✅ |
| **담당자 배정** | ✅ | ✅ | ✅ |
| **티켓 댓글(답변) 등록** | ✅ (공개 댓글만) | ✅ (내부 메모 포함) | ✅ |
| **티켓 상태 변경** (처리 중·답변 요청·외부 대기·해결·취소) | ✅ | ✅ | ✅ |
| **티켓 종료** | ✅ | ✅ | ✅ |
| **새 공지사항 게시 (`NOTICE` 최초 게시 시)** | ✅ (대상 법인/전사) | ✅ | — |

> * 본인이 직접 작성한 티켓 댓글/처리는 본인에게 중복 알림이 뜨지 않습니다.  
> * 이미 게시된 공지사항을 단순 수정할 때는 중복 알림을 보내지 않습니다.

### 5.2 💻 PC 알림 앱 (권장 — 브라우저를 꺼두어도 PC 우측 하단 팝업)
1. 상단 우측의 **`💻 PC 알림 앱`** 버튼을 클릭해 `bumjin-it-notifier.zip`을 다운로드합니다.
   * 포털 화면에서 받으면 **직원용(내 요청 + 공지)**, 관리자 화면에서 받으면 **운영자용(전체 관할 티켓 + 공지)** 토큰이 `config.json`에 자동 포함됩니다.
2. ZIP 압축을 푼 뒤 **`install.bat`** 을 더블클릭합니다.
   * `%LOCALAPPDATA%\BumjinITAMNotifier`에 설치되고 Windows 시작프로그램(`BumjinITAMNotifier.lnk`)에 자동 등록됩니다.
   * 회사 보안 정책(`wscript.exe`/`.vbs` 차단)을 우회하지 않고 정상 허용되도록 `.vbs` 없이 `powershell.exe -WindowStyle Hidden`으로 직접 실행됩니다.
3. 설치 직후 우측 하단에 **`"범진 IT PC 알림이 시작되었습니다"`** 팝업이 뜨고, 작업표시줄 시계 옆 **`^` 트레이**에 남색 **`IT`** 아이콘이 나타납니다.
4. 트레이 `IT` 아이콘 우클릭 메뉴: `IT 포털 열기` · `테스트 알림 띄우기` · `알림 소리 끄기` · `1시간 방해 금지` · `Windows 시작 시 자동 실행` · `종료`.
5. 제거할 때는 압축 폴더 또는 `%LOCALAPPDATA%\BumjinITAMNotifier\uninstall.bat`을 실행합니다.

### 5.3 🔔 브라우저 알림 · 페이지 내 우측 하단 팝업
* **HTTPS 접속 시**: Service Worker(`/sw.js`)를 통해 범진 로고와 `티켓 바로가기`/`공지 바로가기`/`닫기` 버튼이 포함된 Windows 네이티브 알림이 표시됩니다.
* **HTTP 접속 시**: 브라우저가 열려 있는 동안 화면 우측 하단에 동일한 카드형 팝업과 알림음이 표시됩니다.

---

## 6. ITSM 업무 프로세스 흐름도

```mermaid
flowchart LR
    P["직원 포털<br/>(KB 자동 추천 / 카탈로그)"] --> T["티켓 접수<br/>(자동 라우팅 규칙 적용)"]
    T --> N["실시간 알림<br/>(PC 앱 · 브라우저 · SMTP)"]
    T --> A{"승인 필요?"}
    A -- 예 --> AP["다단계 승인<br/>(TicketApproval)"]
    AP --> ST["하위 작업 · 채팅 처리<br/>(Sub-task / 매크로)"]
    A -- 아니오 --> ST
    ST --> R["티켓 해결 (RESOLVED) → 종료 (CLOSED)"]
    R --> KB["KB 도움말 초안 변환<br/>(PortalArticle)"]
    T -. "반복 장애 묶기" .-> PRB["문제 관리 (PRB)<br/>RCA · Workaround"]
    PRB -. "근본 해결 작업" .-> CHG["변경 관리 (CHG / CAB)<br/>작업·롤백 계획 · 일정 충돌 검사"]
```

---

## 7. 코드 구조 및 주요 파일 안내 (수정 시 어디를 볼까?)

```text
Bumjin_ITAM-main/
├── compose.platform.yml              # 운영 Docker Compose (1881 포트, env, extra_hosts)
└── platform/
    ├── Dockerfile                    # Python 3.12-slim + collectstatic + gunicorn 이미지
    ├── requirements.txt              # Python 의존성 목록
    ├── manage.py
    ├── config/
    │   ├── settings.py               # DB(Supabase PostgreSQL / SQLite), 보안, Fernet 키 설정
    │   └── urls.py                   # 전체 페이지 및 /api/v1/* URL 라우팅
    └── operations/
        ├── models.py                 # 전체 DB 모델 + DEFAULT_COMPANIES 정의
        ├── migrations/               # DB 마이그레이션 (0001 ~ 0012)
        ├── auth.py                   # LDAP 로그인, 로컬 로그인, PC 알림 앱 서명 토큰 인증
        ├── policies.py               # 역할·법인·지원팀 권한 범위 필터
        ├── api.py                    # 대시보드, 티켓, 자산, 실시간 알림(ticket_events), PC 앱 ZIP 생성
        ├── itsm_api.py               # 카탈로그, 라우팅, 매크로, 문제, 변경, 조직/법인/사용자 CRUD, 미수거 자산
        ├── services.py               # 티켓/자산 트랜잭션 로직, 메일 큐 호출
        ├── itsm_services.py          # 카탈로그 검증, 순차 승인, 자동 라우팅, 문제/변경 충돌 검사
        ├── portal_content.py         # 공지/도움말 CRUD, 100MB 첨부, 공지 게시 알림 이벤트
        ├── admin_settings.py         # 암호화(Fernet) 설정 저장, LDAP/SMTP 연결 테스트, LDAP 일괄 가져오기 API
        ├── ldap_department.py        # Synology LDAP 연결, 부서/프로필 동기화, 퇴사 계정 비활성화
        ├── ldap_import.py            # LDAP 전체 조직·사용자 대량 일괄 가져오기 (bulk 처리)
        ├── ticket_mail.py            # SMTP 메일 생성 및 백그라운드 비동기 발송
        ├── views.py                  # 로그인/로그아웃/SPA 셸/헬스체크/Service Worker(/sw.js)
        ├── desktop_notifier/         # PC 알림 앱 원본 (install.bat, install.ps1, notifier.ps1, uninstall.*)
        ├── templates/operations/
        │   ├── workspace.html        # 공통 레이아웃·사이드바·헤더·JS/CSS 캐시 버전(?v=...)
        │   └── login.html            # 로그인 페이지
        └── static/operations/
            ├── workspace.js          # 메인 SPA (자산, 티켓, 조직, 설정, 게시판, 알림 폴링)
            ├── itsm_workspace.js     # 카탈로그, 자동화, 문제/변경 관리, 티켓 ITSM 확장 UI
            ├── uploads.js            # 첨부파일·캡처 붙여넣기 업로더
            ├── sw.js                 # 브라우저 푸시 알림 Service Worker
            ├── bumjinicon.png        # 범진 알림 아이콘 로고
            └── workspace.css         # 전체 스타일시트
```

---

## 8. NAS 배포 · 코드 반영 · 재빌드 · 재시작 절차

> **후임자 필수 주의사항 4가지**
> 1. Synology NAS는 `docker compose`가 아니라 **하이픈이 있는 `docker-compose`** (v1.28.5)를 사용합니다. 빌드 시 반드시 `DOCKER_BUILDKIT=1 COMPOSE_DOCKER_CLI_BUILD=1`을 붙여야 합니다.
> 2. Windows PC에서 NAS로 파일을 보낼 때는 Synology SFTP가 꺼져 있으므로 반드시 **`scp -O`** (레거시 SCP 옵션)를 사용해야 합니다.
> 3. `scp` 명령은 비밀번호 입력 프롬프트가 뜨므로 **여러 줄을 한꺼번에 붙여넣지 말고 1줄씩 실행**하세요. (한꺼번에 넣으면 비밀번호 창이 다음 줄을 먹어버립니다.)
> 4. `/volume2/docker/itam-platform.env` 안의 **`ITAM_SETTINGS_KEY`(Fernet 키)** 는 LDAP·SMTP 비밀번호 암호화 키이므로 **절대 삭제하거나 변경하지 마세요.**

---

### 8.1 [가장 자주 사용] 코드 수정 후 NAS 반영 · 재빌드 · 재시작

#### 1단계: 내 PC PowerShell (`PS C:\...>`)에서 수정한 파일만 NAS로 복사
```powershell
cd C:\Users\BJE\Desktop\AI_PJT\Bumjin_ITAM-main\platform

# 예시 1) Python 백엔드 파일 복사
scp -O operations/api.py operations/itsm_api.py gmmaster@10.10.30.220:/volume2/docker/Bumjin_ITAM-main/platform/operations/

# 예시 2) 프런트엔드 JS/CSS 파일 복사
scp -O operations/static/operations/workspace.js operations/static/operations/itsm_workspace.js operations/static/operations/workspace.css gmmaster@10.10.30.220:/volume2/docker/Bumjin_ITAM-main/platform/operations/static/operations/

# 예시 3) HTML 템플릿 복사 (JS/CSS 수정 시 ?v=... 버전 문자열도 함께 올려주면 브라우저 캐시 즉시 갱신)
scp -O operations/templates/operations/workspace.html gmmaster@10.10.30.220:/volume2/docker/Bumjin_ITAM-main/platform/operations/templates/operations/

# 예시 4) PC 알림 앱 폴더 전체 복사
scp -O -r operations/desktop_notifier gmmaster@10.10.30.220:/volume2/docker/Bumjin_ITAM-main/platform/operations/
```

#### 2단계: NAS SSH (`gmmaster@Bumjin_LDAP`)에서 `web` 이미지 재빌드 및 컨테이너 재시작
```bash
cd /volume2/docker/Bumjin_ITAM-main && sudo DOCKER_BUILDKIT=1 COMPOSE_DOCKER_CLI_BUILD=1 docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml build web && sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml up -d --force-recreate web
```

> **정상 반영 확인 포인트**:
> * 빌드 로그의 `[stage-0 5/6] COPY --chown=1000:1000 . ./` 앞에 **`CACHED`가 없어야** 새 코드가 이미지에 들어간 것입니다.
> * 재시작 완료 후 브라우저에서 **`Ctrl + Shift + R`** (강력 새로고침)으로 확인하세요.

---

### 8.2 DB 모델(`models.py`) 변경 및 마이그레이션이 포함된 경우

`operations/migrations/00xx_*.py` 파일이 추가되었다면 복사 후 **재빌드 → `migrate` → 재시작** 순서로 진행합니다.

```bash
cd /volume2/docker/Bumjin_ITAM-main

# 1) 새 이미지 빌드
sudo DOCKER_BUILDKIT=1 COMPOSE_DOCKER_CLI_BUILD=1 docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml build web

# 2) DB 마이그레이션 적용 (외부 PostgreSQL DB에 테이블/컬럼 반영)
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml run --rm web python manage.py migrate

# 3) 새 이미지로 웹 컨테이너 재시작
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml up -d --force-recreate web
```

---

### 8.3 코드 변경 없이 단순 재시작 / 중지 / 상태 확인

```bash
cd /volume2/docker/Bumjin_ITAM-main

# 컨테이너 상태 확인 (Up / healthy 확인)
sudo docker ps

# 웹 컨테이너만 단순 재시작
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml restart web

# 웹 컨테이너 완전 재생성 (env 파일 수정 후 적용할 때 필수!)
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml up -d --force-recreate web

# 실시간 서버 로그 확인 (Ctrl+C로 종료)
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml logs -f --tail=100 web

# 서비스 중지 (데이터는 삭제되지 않음)
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml stop web
```

---

### 8.4 최초 서버 구축 시 환경변수 파일 (`/volume2/docker/itam-platform.env`) 양식

```ini
DJANGO_SECRET_KEY=<충분히_긴_무작위_시크릿키>
PLATFORM_DB_PASSWORD=<DB_비밀번호>
ITAM_ALLOWED_HOSTS=10.10.30.220,127.0.0.1,localhost
ITAM_CSRF_ORIGINS=http://10.10.30.220:1881
ITAM_TRUST_HTTPS_PROXY=0
ITAM_DEBUG=1
ITAM_SETTINGS_KEY=<Fernet_32바이트_URLSafe_Base64_키>
```

> **Fernet 키(`ITAM_SETTINGS_KEY`) 생성 명령** (최초 1회만 생성 후 백업 보관):
> ```bash
> sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml run --rm web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
> ```

---

## 9. 운영 관리 명령어 (계정 생성 · 백업 · 로그 · 점검)

### 9.1 초기 관리자 계정 생성 및 전 법인(`GLOBAL`) 권한 부여
```bash
cd /volume2/docker/Bumjin_ITAM-main

# 1) 초기 관리자 생성 (비밀번호 프롬프트 입력)
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml run --rm web python manage.py bootstrap_admin --username itsm_admin --company BJE --name '통합 관리자'

# 2) 전 법인 GLOBAL 4대 권한 + 기본 법인 지원팀 일괄 부여
sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml exec web python manage.py shell -c "
from django.contrib.auth import get_user_model
from operations.models import Company, RoleGrant, SupportTeam, DEFAULT_COMPANIES
u = get_user_model().objects.get(username='itsm_admin')
for code, name in DEFAULT_COMPANIES:
    c, _ = Company.objects.get_or_create(code=code, defaults={'name': name})
    t, _ = SupportTeam.objects.get_or_create(name=f'{code} IT 지원팀')
    t.companies.add(c)
    t.members.add(u)
for role in ['support_agent', 'asset_manager', 'organization_manager', 'system_admin']:
    RoleGrant.objects.get_or_create(user=u, scope_type='GLOBAL', company=None, role=role)
print('전 법인 권한 설정 완료')
"
```

### 9.2 기존 Excel 자산 원장 이관 및 임시 파일 정리
```bash
# Excel 원장 구조 미리보기 / 실제 이관
python manage.py preview_legacy /path/to/CURRENT_WORKBOOK_COPY.xlsx
python manage.py import_legacy /path/to/CURRENT_WORKBOOK_COPY.xlsx --apply

# 만료된 임시 업로드 파일 정리
python manage.py cleanup_uploads --apply
```

### 9.3 헬스체크 URL
* `GET http://10.10.30.220:1881/health/live` → 웹 프로세스 생존 확인
* `GET http://10.10.30.220:1881/health/ready` → DB 연결 정상 확인 (`{"status": "ready"}`)

---

## 10. 자주 발생하는 문제 및 장애 대응 (FAQ)

| 증상 | 주요 원인 | 해결 방법 |
| :--- | :--- | :--- |
| **빌드했는데 화면이 안 바뀜** | 1) `scp` 복사가 실패해 `COPY` 단계가 `CACHED`됨<br>2) 브라우저 JS/CSS 캐시 | 1) 빌드 로그에 `CACHED`가 없는지 확인<br>2) `workspace.html`의 `?v=` 버전 변경 후 재빌드<br>3) 브라우저 **`Ctrl + Shift + R`** |
| **특정 메뉴/다운로드에서 `Server Error (500)`** | 파일 누락, 마이그레이션 미적용, 또는 Python 예외 | `sudo docker-compose --env-file /volume2/docker/itam-platform.env -f compose.platform.yml logs --tail=80 web` 으로 Traceback 확인 |
| **`relation "operations_..." does not exist`** | 새 마이그레이션 미적용 | `run --rm web python manage.py migrate` 실행 후 `restart web` |
| **LDAP 연결 테스트 실패 (`CERTIFICATE_VERIFY_FAILED`)** | Synology NAS 자체 서명 인증서 | 관리자 설정 → LDAP 연결 → **`TLS 인증서 검증: 끄기`** 선택 후 저장 (또는 포트 `389` 평문 사용) |
| **LDAP/SMTP 설정 저장 시 `ITAM_SETTINGS_KEY` 오류** | `.env`에 Fernet 키 누락 또는 `compose.platform.yml` 미전달 | `/volume2/docker/itam-platform.env`에 `ITAM_SETTINGS_KEY=...` 확인 후 `up -d --force-recreate web` |
| **PC 알림 앱 설치 후 알림이 안 뜸** | 1) 트레이에 `IT` 아이콘이 없음<br>2) 본인이 작성한 댓글로 테스트함 | 1) 작업표시줄 `^` → `IT` 아이콘 우클릭 → **`테스트 알림 띄우기`** 로 팝업 동작 확인<br>2) 다른 계정(예: `itsm_admin` ↔ 직원 계정)으로 댓글·상태 변경 또는 공지 게시 테스트 |
| **Windows에서 `scp` 실행 시 `subsystem request failed`** | Synology SSH에서 SFTP 서브시스템 비활성 | 반드시 **`scp -O`** 옵션 추가 |

---

## 11. 로컬 PC 개발 실행 및 자동 테스트 방법

외부 운영 DB를 건드리지 않고 내 PC에서 SQLite로 안전하게 개발·테스트할 수 있습니다.

```powershell
cd C:\Users\BJE\Desktop\AI_PJT\Bumjin_ITAM-main\platform
$env:ITAM_DEBUG="1"
$env:ITAM_DEV_SQLITE="1"

# 1) 로컬 SQLite 마이그레이션 및 개발 서버 실행
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000

# 2) Django 설정 및 마이그레이션 누락 검사
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run

# 3) 단위·통합 테스트 실행
.\.venv\Scripts\python.exe manage.py test operations.tests.test_itsm operations.test_portal_content operations.test_ticket_mail --noinput

# 4) 프런트엔드 JS 문법 검사
node --check operations\static\operations\workspace.js
node --check operations\static\operations\itsm_workspace.js
node --check operations\static\operations\uploads.js
node --check operations\static\operations\sw.js
```
