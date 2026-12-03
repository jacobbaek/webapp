# My Space

Python Flask로 만든 간단한 메인 페이지, OAuth 로그인 페이지, 본인 전용 사용자 페이지입니다.
Google과 Microsoft는 OpenID Connect, 네이버는 OAuth 2.0을 사용합니다.

## 실행 (Python 3.10 이상)

프로젝트 디렉터리에서 실행합니다. WSL에서는 아래 Linux 명령을 사용하세요.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

`.env`에 공급자별 설정을 입력한 후 실행합니다. Flask의 `SECRET_KEY`는 시작할 때
자동으로 생성되어 메모리에만 보관되므로 직접 설정하지 않아도 됩니다.
`.env` 대신 같은 이름의 환경변수를 직접 설정해도 됩니다. 이미 설정된 환경변수는
`.env`의 같은 이름 값보다 우선하며, 환경변수에 없는 값은 `.env`에서 읽습니다.
배포 환경에서도 아래 공급자 설정과 `PUBLIC_BASE_URL`을 동일한 이름으로 설정하세요.

```bash
python app.py
```

브라우저에서 **http://localhost:5000**에 접속합니다.
자격 증명이 없는 공급자는 로그인 페이지에서 `설정 필요`로 표시됩니다.
실제 로그인에는 각 공급자에 등록한 앱의 클라이언트 ID/비밀키가 반드시 필요합니다.
예제 자격 증명이나 가짜 로그인은 포함하지 않습니다.

## OAuth 공급자 설정

| 공급자 | 등록 위치 | 환경 변수 | 리디렉션 URI |
| --- | --- | --- | --- |
| Google | [Google Cloud Console](https://console.cloud.google.com/apis/credentials) | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | `http://localhost:5000/auth/google/callback` |
| Microsoft | [Microsoft Entra 앱 등록](https://entra.microsoft.com/) | `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET`, `MICROSOFT_TENANT_ID` | `http://localhost:5000/auth/microsoft/callback` |
| 네이버 | [네이버 개발자센터](https://developers.naver.com/apps/) | `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | `http://localhost:5000/auth/naver/callback` |

- Google: 웹 애플리케이션 OAuth 클라이언트를 만들고 동의 화면을 설정합니다. 테스트 모드이면 로그인할 계정을 테스트 사용자에 추가합니다.
- Microsoft: **단일 테넌트** 앱을 등록하고 Web 플랫폼에 리디렉션 URI를 추가합니다. 애플리케이션 ID, 클라이언트 비밀의 **값**(비밀 ID 아님), 디렉터리 테넌트 UUID를 사용합니다. `common` 등 다중 테넌트 별칭은 지원하지 않습니다. 이 예제는 해당 디렉터리 사용자용입니다.
- 네이버: 네이버 로그인 API를 선택하고 PC 웹 서비스 URL과 Callback URL을 등록합니다. 이름과 이메일 제공 항목을 설정합니다. 개발 상태에서는 허용된 테스트 계정으로 로그인합니다.
- URL의 호스트·포트·경로가 등록값과 정확히 일치해야 합니다. 주소를 바꾸면 `PUBLIC_BASE_URL`과 공급자 콘솔의 리디렉션 URI를 함께 변경하세요.
- 사용자가 동의하지 않았거나 공급자가 제공하지 않는 이름·이메일은 `제공되지 않음`으로 표시합니다. 계정 연결이나 공급자 간 이메일 기반 병합은 하지 않습니다.

### Microsoft 리디렉션 URI 등록

1. Microsoft Entra 관리 센터에서 **앱 등록** → 사용할 앱 → **인증**으로 이동합니다.
2. **플랫폼 추가** → **웹**을 선택합니다. 웹 플랫폼이 이미 있으면 해당 플랫폼에 URI를 추가합니다.
3. 기본 로컬 설정이라면 리디렉션 URI에 `http://localhost:5000/auth/microsoft/callback`을 입력하고 저장합니다.
4. 다시 로그인을 시도합니다.

`AADSTS500113: No reply address is registered for the application` 오류가 발생하면
`.env`의 `MICROSOFT_CLIENT_ID`에 해당하는 앱에 위 URI가 등록되어 있는지 확인하세요.
`PUBLIC_BASE_URL`을 변경했다면 해당 주소 뒤에 `/auth/microsoft/callback`을 붙인 URI를 등록해야 합니다.

## 동작 및 개인정보

- `/`: 메인 화면 → Login 버튼 → `/login` → 공급자 인증 → `/me`.
- `/me`는 현재 서버 세션에 속한 사용자 이름, 이메일, 로그인 공급자, 공급자 사용자 ID만 표시합니다. 다른 사용자의 ID를 URL로 입력해 조회하는 기능은 없습니다.
- 브라우저 쿠키에는 프로필이나 OAuth 토큰이 아닌 서명된 임의 세션 ID만 저장합니다. OAuth 토큰은 프로필 조회 후 보관하지 않습니다.
- 비밀키는 앱 인스턴스가 시작될 때마다 새로 생성되고 프로세스 종료 시 폐기됩니다. 재시작하면 기존 로그인과 진행 중인 OAuth 인증이 무효화되어 다시 로그인해야 합니다. 기존 `.env`의 `SECRET_KEY`는 사용하지 않습니다.
- 로그인 시 세션 ID를 재발급합니다. 서버 측 파일 세션에는 프로필과 OAuth 인증 중 임시 state/nonce가 저장되며 세션 유효기간은 30분입니다. 별도 회원 DB는 없습니다.
- CSRF 토큰을 검증하는 POST 요청으로 로그아웃하며 로컬 세션을 삭제합니다. Google/Microsoft/네이버 자체 계정에서는 로그아웃하지 않습니다.
- 프로필이 담긴 응답을 포함해 모든 응답에 `Cache-Control: no-store`를 설정합니다.
- 파일 세션은 `instance/sessions`에 저장됩니다. 만료 시 접근은 차단되지만 파일이 만료 즉시 물리적으로 지워지는 것은 아닙니다. 실제 개인정보 운영에는 보존·삭제 정책과 서버 접근 통제가 필요합니다.

## 테스트

```bash
python -m unittest discover -s tests -v
```

테스트는 공급자 응답을 모킹하여 로그인 성공/실패, 세션 분리, 로그아웃 및 CSRF를 확인합니다.
외부 OAuth 로그인은 실제 자격 증명을 등록한 뒤 각 공급자의 계정으로 별도 확인해야 합니다.

## 배포 주의

내장 개발 서버와 로컬 파일 세션은 로컬 데모용입니다. 운영에서는 HTTPS와 production WSGI 서버를 사용하고,
Flask-Session의 Redis 등 공유 세션 저장소로 전환하여 TTL·삭제 정책을 구성하세요.
자동 생성된 키는 앱 인스턴스마다 다르므로 여러 워커나 서버 인스턴스에서 세션을 공유할 수 없습니다.
다중 워커 운영에는 안전하게 공유되는 키 관리 방식을 별도로 구현해야 합니다.
`PUBLIC_BASE_URL=https://your-domain.example`로 설정하면 Secure 쿠키와 HSTS가 활성화됩니다.
기본 Host 허용 목록은 해당 URL의 호스트로 제한되며 로컬 실행에서는 localhost와 127.0.0.1을 허용합니다.
역방향 프록시 환경에서는 원래 Host를 보존하도록 설정하세요.
실제 `.env`, 세션 파일과 비밀키를 저장소에 커밋하거나 공개하지 마세요.
