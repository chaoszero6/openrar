// Folder window stand-in: accepts CF_HDROP like Explorer and copies the files into argv[1]
#include <windows.h>
#include <ole2.h>
#include <shellapi.h>
#include <shlobj.h>
#include <stdio.h>
static wchar_t dir[MAX_PATH*4]; static FILE* lg;
struct T : IDropTarget {
  STDMETHODIMP QueryInterface(REFIID r, void** p){ if(r==IID_IUnknown||r==IID_IDropTarget){*p=this;return S_OK;} *p=0; return E_NOINTERFACE; }
  STDMETHODIMP_(ULONG) AddRef(){return 2;} STDMETHODIMP_(ULONG) Release(){return 1;}
  STDMETHODIMP DragEnter(IDataObject* o, DWORD, POINTL, DWORD* e){ FORMATETC f={CF_HDROP,0,DVASPECT_CONTENT,-1,TYMED_HGLOBAL};
    STGMEDIUM m; HRESULT g=o->GetData(&f,&m);
    // like Explorer, look at the names while the mouse is still moving
    UINT n=0; if(g==S_OK){ n=DragQueryFileW((HDROP)m.hGlobal,~0u,0,0); ReleaseStgMedium(&m);} IEnumFORMATETC* en=0; HRESULT x=o->EnumFormatEtc(DATADIR_GET,&en); if(en) en->Release();
    fprintf(lg,"enter allowed=%lx hdrop=%lx names=%u enum=%lx\n",*e,o->QueryGetData(&f),n,x); fflush(lg); *e=DROPEFFECT_COPY&*e; return S_OK; }
  STDMETHODIMP DragOver(DWORD, POINTL, DWORD* e){ *e&=DROPEFFECT_COPY; return S_OK; }
  STDMETHODIMP DragLeave(){ return S_OK; }
  STDMETHODIMP Drop(IDataObject* o, DWORD, POINTL, DWORD* e){ FORMATETC f={CF_HDROP,0,DVASPECT_CONTENT,-1,TYMED_HGLOBAL}; STGMEDIUM m;
    if(o->GetData(&f,&m)==S_OK){ HDROP h=(HDROP)m.hGlobal; UINT n=DragQueryFileW(h,~0u,0,0);
      for(UINT i=0;i<n;i++){ wchar_t p[2048],q[4096]; DragQueryFileW(h,i,p,2048); swprintf(q,4096,L"%ls\\%ls",dir,wcsrchr(p,L'\\')+1); BOOL ok=CopyFileW(p,q,0); fprintf(lg,"copy %ls %d\n",p,ok);} ReleaseStgMedium(&m);} fflush(lg);
    *e=DROPEFFECT_COPY; return S_OK; }
};
int WINAPI WinMain(HINSTANCE hi,HINSTANCE,LPSTR,int){ int c; LPWSTR* v=CommandLineToArgvW(GetCommandLineW(),&c); wcscpy(dir,v[1]); wchar_t l[4096]; swprintf(l,4096,L"%ls.log",dir); lg=_wfopen(l,L"w");
  OleInitialize(0); WNDCLASSW w={}; w.lpfnWndProc=DefWindowProcW; w.hInstance=hi; w.lpszClassName=L"T"; w.hbrBackground=(HBRUSH)(COLOR_WINDOW+1); RegisterClassW(&w);
  HWND h=CreateWindowW(L"T",L"target",WS_OVERLAPPEDWINDOW|WS_VISIBLE,860,60,460,560,0,0,hi,0); static T t; RegisterDragDrop(h,&t); MSG m; while(GetMessageW(&m,0,0,0)){TranslateMessage(&m);DispatchMessageW(&m);} }
