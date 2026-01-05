import {
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';

import { IFileBrowserFactory } from '@jupyterlab/filebrowser';
import { IDocumentManager } from '@jupyterlab/docmanager';
import { INotebookTracker, NotebookPanel, INotebookModel } from '@jupyterlab/notebook';
import { requestAPI } from './handler';
import { IDisposable, DisposableDelegate } from '@lumino/disposable';
import { DocumentRegistry } from '@jupyterlab/docregistry';
import { Widget } from '@lumino/widgets';
import { showDialog, Dialog } from '@jupyterlab/apputils';
import { UUID } from '@lumino/coreutils';

// [1] 장부 생성 (Flag Storage)
// Key: Notebook ID, Value: 현재 실행 중인 Cell UUID
const activeSessions = new Set<string>(); 
const sessionCellMap = new Map<string, string>(); // 노트북 ID -> Cell ID 매핑
const pollingGuard = new Map<string, boolean>();  // Cell ID -> 실행 허가 여부 (Flag)

/**
 * 상태 표시 위젯 (아이콘 기반)
 */
class BackgroundStatusWidget extends Widget {
  constructor(
	  interruptCallback: () => void,
	  stopCallback: () => void
  ) {
    super();
    this.addClass('jp-BackgroundStatus');
    
    this.node.style.margin = 'auto 5px';
    this.node.style.display = 'none';
    this.node.style.alignItems = 'center';
    this.node.style.gap = '8px';

    const greenIcon = document.createElement('span');
    greenIcon.textContent = '🟢';
    greenIcon.title = 'BG mode on';
    greenIcon.style.cursor = 'help';
    greenIcon.style.fontSize = '14px';

    const yellowIcon = document.createElement('span');
    yellowIcon.textContent = '🟡';
    yellowIcon.title = 'Interrupt (Pause)';
    yellowIcon.style.cursor = 'pointer';
    yellowIcon.style.fontSize = '14px';
    yellowIcon.onclick = (e) => {
        e.stopPropagation();
        interruptCallback(); // 노란 버튼 클릭 시 실행
    };

    const redIcon = document.createElement('span');
    redIcon.textContent = '🔴';
    redIcon.title = 'BG mode off';
    redIcon.style.cursor = 'pointer';
    redIcon.style.fontSize = '14px';
    redIcon.onclick = (e) => {
        e.stopPropagation();
        stopCallback();
    };

    this.node.appendChild(greenIcon);
    this.node.appendChild(yellowIcon);
    this.node.appendChild(redIcon);
  }
}

class BackgroundWidgetFactory implements DocumentRegistry.IWidgetExtension<NotebookPanel, INotebookModel> {
  constructor(
	private interruptAction: (panel: NotebookPanel) => void,  
	private stopAction: (panel: NotebookPanel) => void
  ) {}

  createNew(panel: NotebookPanel, context: DocumentRegistry.IContext<INotebookModel>): IDisposable {
    const widget = new BackgroundStatusWidget(
	() => this.interruptAction(panel),
	() => this.stopAction(panel)
    );
    panel.toolbar.insertItem(10, 'background-status', widget);
    return new DisposableDelegate(() => {
      widget.dispose();
    });
  }
}

const plugin: JupyterFrontEndPlugin<void> = {
  id: 'jupyterlab-background-executor:plugin',
  description: 'A JupyterLab extension to execute cells in the background.',
  autoStart: true,
  requires: [IFileBrowserFactory, IDocumentManager, INotebookTracker],

  activate: (
    app: JupyterFrontEnd,
    factory: IFileBrowserFactory,
    docManager: IDocumentManager,
    notebookTracker: INotebookTracker
  ) => {
    console.log('JupyterLab extension activated!');

    const updateVisuals = (widget: NotebookPanel, isOn: boolean) => {
      widget.node.style.border = isOn ? '6px solid #4caf50' : '';
      const iter = widget.toolbar.children();
      let item = iter.next();
      while (!item.done) {
        const toolbarWidget = item.value;
        if (toolbarWidget.hasClass('jp-BackgroundStatus')) {
            toolbarWidget.node.style.display = isOn ? 'flex' : 'none';
            break;
        }
        item = iter.next();
      }
    };

    // [신규] 5-2) Interrupt 로직
    const interruptBackgroundProcess = async (panel: NotebookPanel) => {
        // 물어보지 않고 즉시 실행하거나, 가볍게 확인 가능 (여기선 즉시 실행)
        try {
            await requestAPI('interrupt', {
                method: 'POST',
                body: JSON.stringify({ cell_id: "global" })
            });
            console.log("[Interrupt] Signal sent.");
            // 주의: 여기서 updateVisuals(false)를 하지 않습니다! (백그라운드 모드 유지)
        } catch (error) {
            console.error("Failed to interrupt:", error);
            alert(`중단 실패: ${error}`);
        }
    };

    // [2] 중단 로직 (Backend Kill + Frontend Flag OFF)
    const stopBackgroundProcess = async (panel: NotebookPanel) => {
        const result = await showDialog({
            title: '🛑 백그라운드 중단',
            body: '현재 실행 중인 백그라운드 프로세스를 강제 종료하고\n일반 모드로 돌아가시겠습니까?\n(저장되지 않은 데이터는 소실됩니다.)',
            buttons: [
                Dialog.cancelButton({ label: '취소' }),
                Dialog.warnButton({ label: '종료 (Kill)' })
            ]
        });

        if (result.button.accept) {
            try {
                // A. Frontend Loop 즉시 차단 (Flag 내리기)
                const runningCellId = sessionCellMap.get(panel.id);
                if (runningCellId) {
                    console.log(`[Stop] Dropping flag for Cell ID: ${runningCellId}`);
                    pollingGuard.set(runningCellId, false); // 깃발 내림 -> pollLogs가 보고 멈춤
                    sessionCellMap.delete(panel.id);
                }

                // B. Backend Kill
                await requestAPI('stop', {
                    method: 'POST',
                    body: JSON.stringify({ cell_id: "global" })
                });

                // C. UI Reset
                if (activeSessions.has(panel.id)) {
                    activeSessions.delete(panel.id);
                }
                updateVisuals(panel, false);
                
                console.log("[Stop] Process killed and UI reset.");

            } catch (error) {
                console.error("Failed to stop process:", error);
                alert(`중단 실패: ${error}`);
            }
        }
    };

    app.docRegistry.addWidgetExtension('Notebook', new BackgroundWidgetFactory(interruptBackgroundProcess, stopBackgroundProcess));

    const commandRunInBg = 'background-executor:run-in-background';
    const isSamePath = (pathA: string, pathB: string) => {
        if (!pathA || !pathB) return false;
        const normA = pathA.trim().replace(/^\/+/, '');
        const normB = pathB.trim().replace(/^\/+/, '');
        return normA === normB;
    };

    // [3] 폴링 함수 (Flag 확인 로직 추가)
    // 인자에 cellId 추가됨
    const pollLogs = async (widget: NotebookPanel, cellModel: any, startCursor: number, cellId: string) => {
        let cursor = startCursor;

        (cellModel as any).outputs.clear();

        const checkLog = async () => {
            // [핵심] 장부 검사: 깃발이 내려갔으면(false) 즉시 퇴근(return)
            if (pollingGuard.get(cellId) === false) {
                console.log(`[Poll] Stopped by user flag. Cell ID: ${cellId}`);
                return; 
            }

            try {
                const response = await requestAPI<any>(`get-example?cursor=${cursor}`);
                if (response.content && response.content.length > 0) {
                    const text = response.content;
                    (cellModel as any).outputs.add({
                        output_type: 'stream', name: 'stdout', text: text
                    });
                    cursor = response.next_cursor;
                    
		    // [중요 수정 부분] Finish 감지 시 -> UI 및 장부 정리 로직 추가!
                if (text.includes("--- [Cell Execution Finish] ---") || text.includes("--- [Cell Execution Interrupted by User] ---")) {
                    console.log("Job Finished or Interrupted. Cleaning up UI.");
		   
		    pollingGuard.delete(cellId);
                   
		    await widget.context.save();

                    return;
                    }
                }
            } catch (e) { 
                // 에러 발생 시(서버 죽음 등) 장부 확인 후 종료 결정
                if (pollingGuard.get(cellId) === false) return;
            }

            // 1초 뒤 재귀 호출
            setTimeout(checkLog, 1000);
        };
        checkLog();
    };

    const syncOfflineLogs = async (widget: NotebookPanel) => {
        try {
            console.log("[Sync] Fetching full logs...");
            const response = await requestAPI<any>('get-example?cursor=0');
            const fullLog = response.content || "";
            const nextCursor = response.next_cursor;
            
            if (!fullLog) return;

            const regex = /--- \[Cell Execution Start ID: (.+?)\] ---\n([\s\S]*?)(?=--- \[Cell Execution Start ID:|$)/g;
            let match;
            const uniqueResults = new Map<string, string>();

            while ((match = regex.exec(fullLog)) !== null) {
                const logId = match[1].trim();
                const logContent = match[2];
                uniqueResults.set(logId, logContent);
            }

            // @ts-ignore
            const cells = widget.content.widgets;
            let foundCount = 0;

            uniqueResults.forEach((content, uuid) => {
                const targetCell = cells.find((c: any) => {
                    const metaId = (c.model.sharedModel as any).getMetadata('bg_execution_id');
                    return metaId === uuid;
                });

                if (targetCell) {
                    (targetCell.model as any).outputs.clear();
                    (targetCell.model as any).outputs.add({
                        output_type: 'stream', name: 'stdout', text: content
                    });
                    foundCount++;

                    // 실행 중이라면 폴링 연결
                    if (!content.includes("--- [Cell Execution Finish] ---")) {
                        // [Sync] 복구 시에도 깃발 올리기
                        pollingGuard.set(uuid, true);
                        sessionCellMap.set(widget.id, uuid);
			pollLogs(widget, targetCell.model, nextCursor, uuid);
                    }
                }
            });
            
            if (foundCount > 0) {
                alert(`동기화 완료: ${foundCount}개의 최신 셀 결과를 복구했습니다.`);
            }
        } catch (e) { console.error("[Sync] Error:", e); }
    };

    notebookTracker.widgetAdded.connect(async (sender, widget) => {
        await widget.sessionContext.ready;
        setTimeout(async () => {
            try {
                if (activeSessions.has(widget.id)) return;
                const status = await requestAPI<any>('get-example');
                
                if (status.status === 'running' && isSamePath(status.path, widget.context.path)) {
                    const result = await showDialog({
                        title: '⚠️ 백그라운드 실행 내역 감지',
                        body: `이 노트북(${status.path})은 현재 백그라운드(PID: ${status.pid})에서 실행 중입니다.\n\n최신 결과를 복구하고 연결하시겠습니까?`,
                        buttons: [
                            Dialog.cancelButton({ label: '그냥 실행 (No)' }),
                            Dialog.okButton({ label: '연결 및 복구 (Yes)' })
                        ]
                    });

                    if (result.button.accept) {
                        activeSessions.add(widget.id);
                        updateVisuals(widget, true);
                        syncOfflineLogs(widget);
                    }
                }
            } catch (e) {}
        }, 800);
        
        widget.node.addEventListener('keydown', (event: KeyboardEvent) => {
            if (event.ctrlKey && event.key === 'Enter') {
                if (activeSessions.has(widget.id)) {
                    event.stopPropagation();
                    event.preventDefault();
                    runInBackground(widget);
                }
            }
        }, true);
    });

    // [4] 백그라운드 전송 로직 (Flag 등록 추가)
    const runInBackground = async (widget?: NotebookPanel) => {
      const currentWidget = widget || notebookTracker.currentWidget;
      if (!currentWidget) return;
      const activeCell = currentWidget.content.activeCell;
      if (!activeCell) return;

      const originalBg = activeCell.node.style.backgroundColor;
      activeCell.node.style.backgroundColor = '#e8f5e9';

      try {
        let uniqueId = (activeCell.model.sharedModel as any).getMetadata('bg_execution_id');

        if (!uniqueId) {
            uniqueId = UUID.uuid4();
            (activeCell.model.sharedModel as any).setMetadata('bg_execution_id', uniqueId);
            await currentWidget.context.save();
        }

        const codeText = activeCell.model.sharedModel.getSource();
        const notebookPath = currentWidget.context.path;

        // [Start] 시작 시 깃발 올리기 (True)
        pollingGuard.set(uniqueId, true);
        sessionCellMap.set(currentWidget.id, uniqueId); // 현재 세션이 이 셀을 돌리고 있다고 기록

        const reply = await requestAPI<any>('get-example', {
          method: 'POST',
          body: JSON.stringify({ code: codeText, path: notebookPath, cell_id: uniqueId })
        });
        
        console.log("Success: Sent to background.");
        // 폴링 시작 (ID 전달)
	pollLogs(currentWidget, activeCell.model, reply.start_cursor, uniqueId);
      } catch (reason) {
        console.error("Failed to send code error:", reason);
        alert(`Failed to send code.\nReason: ${reason}`);
        activeCell.node.style.backgroundColor = '#ffebee';
        // 실패 시 깃발 내리기
        const id = (activeCell.model.sharedModel as any).getMetadata('bg_execution_id');
        if (id) pollingGuard.delete(id);
      } finally {
        setTimeout(() => { activeCell.node.style.backgroundColor = originalBg; }, 300);
      }
    };

    app.commands.addCommand(commandRunInBg, {
      label: 'Run in Background',
      iconClass: 'jp-MaterialIcon jp-FolderIcon',
      execute: async () => {
        const widget = factory.tracker.currentWidget;
        if (!widget) return;
        const file = widget.selectedItems().next();

        if (file && file.value) {
          const path = file.value.path;
          const notebookWidget = docManager.openOrReveal(path);
          
          if (notebookWidget) {
            const id = notebookWidget.id;
            
            if (activeSessions.has(id)) {
                stopBackgroundProcess(notebookWidget as NotebookPanel);
            } else {
                const result = await showDialog({
                    title: '⚡ 백그라운드 모드 시작',
                    body: `백그라운드 모드를 시작합니다.\n\n진행하시겠습니까?`,
                    buttons: [
                        Dialog.cancelButton({ label: '취소' }),
                        Dialog.okButton({ label: '확인' })
                    ]
                });

                if (result.button.accept) {
                    activeSessions.add(id);
                    updateVisuals(notebookWidget as NotebookPanel, true);
                }
            }
          }
        } else {
          alert("No file selected.");
        }
      }
    });

    app.contextMenu.addItem({ command: commandRunInBg, selector: '.jp-DirListing-item[data-file-type="notebook"]', rank: 5 });
  }
};

export default plugin;
