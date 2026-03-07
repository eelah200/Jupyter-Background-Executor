# Jupyter Lab Background Cell Executor

A JupyterLab extension to execute cells in the background.
This extension is composed of a Python package named `jupyter_background_executor` for the server extension and a NPM package named `jupyterlab-background-executor` for the frontend extension.

## Overview & Motivation

대규모 GPU 서버 환경에서 AI 알고리즘을 구동할 때, 브라우저 세션이 종료되면 Jupyter 환경의 실행도 함께 중단되는 문제를 해결하기 위해 개발되었습니다. 

기존의 백그라운드 실행 도구들(nohup 등)은 파이썬 파일(.py) 전체를 가동해야 하므로 Jupyter 특유의 대화형(Interactive) 개발 장점을 살리지 못했습니다. 이를 해결하기 위해 개별 셀(Cell) 단위로 코드를 백그라운드에서 실시간 실행할 수 있도록 서버 확장과 프론트엔드 확장을 결합하여 구현했습니다.

## Key Features

* **Cell-level Background Execution**: 브라우저 창을 닫아도 학습 및 테스트 코드가 서버에서 안전하게 구동됩니다.
* **Lightweight Process Separation**: 외부 패키지 의존성 없이 파이썬 내장 `subprocess` 라이브러리만을 활용하여, 프론트엔드 세션과 독립적으로 동작하는 백그라운드 실행 환경을 구축했습니다.
* **Pip Packaging**: 폐쇄망이나 타 서버 환경에서도 쉽게 설치하여 사용할 수 있도록 모듈화했습니다.

## Technical Troubleshooting

**1. 외부 의존성 최소화 및 독립적인 자식 프로세스 생성**
* **Issue**: 프론트엔드 연결이 끊기면 프로세스가 죽는 한계를 극복해야 했으나, 외부 OS 종속적인 도구(tmux 등)를 사용하면 패키지 이식성이 떨어지는 문제가 있었습니다.
* **Solution**: 파이썬의 `subprocess` 라이브러리를 활용하여 메인 프로세스와 완전히 분리된 독립적인 자식 프로세스를 생성하는 방식으로 아키텍처를 재설계했습니다. 이를 통해 추가 도구 설치 없이 시스템을 경량화했습니다.

**2. 작업 디렉토리 동기화 및 파일 I/O 에러 해결**
* **Issue**: `subprocess`로 분리된 백그라운드 프로세스가 사용자의 기본 작업 디렉토리 경로를 인식하지 못해 파일 I/O 에러가 발생했습니다.
* **Solution**: 기본 워킹 디렉토리 경로를 환경 변수로 명시적으로 바인딩하여, 백그라운드 런타임에서도 로컬 셀과 완벽하게 동일한 환경에서 동작하도록 동기화했습니다.

---

## Requirements

* JupyterLab >= 4.0.0

## Install

To install the extension, execute:
```bash
pip install jupyter_background_executor

pip uninstall jupyter_background_executor

jupyter server extension list

jupyter labextension list

# Clone the repo to your local environment
# Change directory to the jupyter_background_executor directory

# Install package in development mode
pip install -e ".[test]"

# Link your development version of the extension with JupyterLab
jupyter labextension develop . --overwrite

# Server extension must be manually installed in develop mode
jupyter server extension enable jupyter_background_executor

# Rebuild extension Typescript source after making changes
jlpm build

# Watch the source directory in one terminal, automatically rebuilding when needed
jlpm watch

# Run JupyterLab in another terminal
jupyter lab

jupyter lab build --minimize=False

# Server extension must be manually disabled in develop mode
jupyter server extension disable jupyter_background_executor
pip uninstall jupyter_background_executor

pip install -e ".[test]"
# Each time you install the Python package, you need to restore the front-end extension link
jupyter labextension develop . --overwrite

pytest -vv -r ap --cov jupyter_background_executor

jlpm
jlpm test

