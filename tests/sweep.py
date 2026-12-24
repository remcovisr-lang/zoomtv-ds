import os, sys, time, shutil, traceback, threading
WERK = os.environ.get("ZOOMTV_TESTWERK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "werk"))
os.environ['APPDATA']=os.path.join(WERK,'appdata_sweep')
shutil.rmtree(os.environ['APPDATA'], ignore_errors=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import faulthandler; faulthandler.dump_traceback_later(420, exit=True)
import PySide6.QtWidgets as _W
_RealMenu=_W.QMenu
class _AutoMenu(_RealMenu):
    def exec(self, *a, **k): return fake_menu_exec(self)
_W.QMenu=_AutoMenu
_RealBox=_W.QMessageBox
import zoomtv as z, ui_theme as T
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QMenu, QInputDialog, QFileDialog, QToolButton, QPushButton
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QTimer, Qt
import locale
ERR=[]; CUR=['start']
def hook(t,e,tb):
    ERR.append((CUR[0], ''.join(traceback.format_exception(t,e,tb))))
sys.excepthook=hook
threading.excepthook=lambda a: ERR.append((CUR[0]+' [thread]', ''.join(traceback.format_exception(a.exc_type,a.exc_value,a.exc_traceback))))
# ---- niet-blokkerende vervangers
BLACK=('Afsluiten','afsluiten','Playlist openen','Xtream Codes-account','Indeling aanpassen','Knoppen in de balk','Indigo (','Nacht (','Petrol (','Bordeaux (','Bos (','Grafiet (')
depth=[0]
def fake_menu_exec(self, *a, **k):
    if depth[0]>2: return None
    depth[0]+=1
    try:
        for act in list(self.actions()):
            if act.isSeparator() or not act.isEnabled(): continue
            if act.menu(): fake_menu_exec(act.menu()); continue
            if any(b in act.text() for b in BLACK): continue
            CUR[0]=f'menu:{act.text()[:50]}'; print('   menu-item:', act.text()[:60], flush=True)
            try: act.trigger()
            except Exception: ERR.append((CUR[0], traceback.format_exc()))
    finally: depth[0]-=1
    return None
def fake_dlg_exec(self):
    if hasattr(self,'_ok'): self._ok()
    else: self.accept()
    return self.result()
QDialog.exec=fake_dlg_exec
QMessageBox.exec=lambda self: 0
for n in ('information','warning','critical','about'): setattr(QMessageBox, n, staticmethod(lambda *a, **k: QMessageBox.Ok))
QMessageBox.question=staticmethod(lambda *a, **k: QMessageBox.Yes)
QInputDialog.getText=staticmethod(lambda *a, **k: ('', False))
QFileDialog.getOpenFileName=staticmethod(lambda *a, **k: ('', ''))
QFileDialog.getExistingDirectory=staticmethod(lambda *a, **k: '')
QFileDialog.getSaveFileName=staticmethod(lambda *a, **k: ('', ''))
QDesktopServices.openUrl=staticmethod(lambda *a, **k: True)

app=QApplication(sys.argv); app.setStyle("Fusion"); app.setStyleSheet(T.STYLESHEET); locale.setlocale(locale.LC_NUMERIC,'C')
import mpv
w=z.MainWindow(mpv); app.main_window=w
w.s.update(source='xtream', xt_server='http://127.0.0.1:8780', xt_user='jan', xt_pass='geheim')
w.restore_geometry(); w.resize(1800,1000); w.show_initial()
def init(): w.init_player(); w.player['gpu-sw']=True; w.player['ao']='null'
QTimer.singleShot(100, init)
steps=[]
def step(name):
    def deco(fn): steps.append((name,fn)); return fn
    return deco
def run_steps(i=0):
    if i>=len(steps):
        finish(); return
    name,fn=steps[i]; CUR[0]=name; print(f'>> {i} {name}', flush=True)
    try: delay=fn() or 0.8
    except Exception: ERR.append((name, traceback.format_exc())); delay=0.5
    QTimer.singleShot(int(delay*1000), lambda: run_steps(i+1))
QTimer.singleShot(5000, run_steps); print('gestart', flush=True)

@step('live + spelen')
def _():
    w.go('live'); w.group.setCurrentIndex(0); w.on_item(w.list.item(0)); return 3
@step('alle handle_key-toetsen')
def _():
    for k in ['i','e','ESC','UP','DOWN','LEFT','RIGHT','PGUP','PGDWN','z','z','z','z','z','z','z','+','-','r','m','m','SPACE','SPACE',
              '[',']','SZ+','SZ-','CROP+','CROP-','Ctrl+UP','Ctrl+DOWN','Ctrl+LEFT','Ctrl+RIGHT','a','s','d','BS','Ctrl+d','Ctrl+d',
              'WHEEL_UP','WHEEL_DOWN','MBTN_MID','MBTN_MID','n','HOME','1','2','ENTER','l','l']:
        CUR[0]=f'key:{k}'; w.handle_key(k)
    return 2
@step('alle hoofdmenu-acties')
def _():
    for act in list(w.actions()):
        t=act.text()
        if act.isSeparator() or any(b in t for b in BLACK) or 'Volledig' in t or 'TV-gids' in t: continue
        CUR[0]=f'actie:{t[:50]}'
        try: act.trigger()
        except Exception: ERR.append((CUR[0], traceback.format_exc()))
    return 2
@step('rechtsklik-menu (alle items)')
def _():
    w.go('live'); w.play(1); w.show_context_menu(); return 2
@step('zender- en groepmenu')
def _():
    w.go('live'); w.group.setCurrentIndex(1)
    w.s['favorites']=[w.channels[i].url for i in (0,1,2)]; w.refresh_list()
    r=w.list.visualItemRect(w.list.item(1)); w.list_menu(r.center())
    r=w.group.visualItemRect(w.group.item(3)); w.group_menu(r.center())
    w.s['hidden_groups']=[]; w.refresh_groups(); return 1
@step('kijkmodus + bedieningsbalk-knoppen (live)')
def _():
    w.group.setCurrentIndex(0); w.play(0); w.enter_player(); w.on_single_click(); return 1.5
@step('balk-knoppen live klikken')
def _():
    for b in w.ctl.findChildren(QToolButton):
        if not b.isVisible() or b in (w.ctl.b_fs, w.ctl.b_home, w.ctl.b_set, w.ctl.b_quit): continue
        CUR[0]=f'balk:{b.text()}'
        b.click()
    w.ctl.vol.setValue(40); return 2
@step('zoompaneel-schuiven')
def _():
    w.ctl._zoom_menu(); w.set_superzoom_strength(20); w.set_superzoom_crop(12); w.set_zoom(5, remember=True); return 3
@step('bovenrand/overlay/mini')
def _():
    w.topnav.pop(0); w.overlay.slide_in(); w.mini.open()
    for k in ['DOWN','DOWN','RIGHT','LEFT','PGDWN','PGUP','ENTER']: w.mini.key(k)
    w.mini.key('ESC'); w.topnav.hide(); w.overlay.slide_out(); return 1
@step('tv-gids: openen, rechtsklik, klikken, volledig scherm')
def _():
    w.exit_player(); w.open_guide(); g=w.guide; v=g.view
    for r in range(min(4,len(v.rows))):
        progs=v.rows[r][4]
        for k in (0, len(progs)//2, len(progs)-1):
            CUR[0]=f'gids-rij{r}-prog{k}'
            g.on_context(r,k,v.mapToGlobal(v.rect().center()))
            g.on_prog_click(r,k)
    g.fs_btn.click(); g.fs_btn.click(); g.next_screen(); g.only_epg.setChecked(False); g.search.setText('NPO'); g.search.setText('')
    g.group.setCurrentIndex(2); g.hide(); return 3
@step('zoeken + menu')
def _():
    w.open_search('Journaal'); return 1
@step('zoekresultaten aanklikken')
def _():
    d=w.search_dlg
    for i in range(d.res.count()):
        it=d.res.item(i)
        if it.data(Qt.UserRole):
            CUR[0]=f'zoek:{it.text()[:30]}'
            d.menu(d.res.visualItemRect(it).center()); d.activate(it)
            break
    d.close(); return 3
@step('herinnering afgaan')
def _():
    w.s['reminders'].append(dict(id='t',channel_url=w.channels[0].url,channel_name='x',title='Test',start=time.time()+30)); w.check_reminders()
    for p in getattr(w,'_popups',[]): p.watch()
    return 2
@step('opnemen nu/stop + programma + planner')
def _():
    w.exit_player(); w.go('live'); w.play(0); w.record_now(); return 3
@step('opnemen stop + dialogen')
def _():
    w.record_now(); w.record_current_programme(); w.schedule_dialog(); w.go('recs')
    for b in w.recs_page.findChildren(QPushButton):
        CUR[0]=f'opnames:{b.text()}'
        (w.recs_page.table.setCurrentRow(0) if hasattr(w.recs_page.table,"setCurrentRow") else w.recs_page.table.selectRow(0)); b.click()
    return 2
@step('films')
def _():
    w.go('movies'); return 4
@step('film kiezen, sorteren, zoeken, categorieen')
def _():
    f=w.films
    for i in range(f.cat_list.count()): f.cat_list.setCurrentRow(i)
    for i in range(f.sort.count()): f.sort.setCurrentIndex(i)
    f.search.setText('nummer'); f.refresh(); f.search.setText(''); f.cat_list.setCurrentRow(0)
    f.grid.setCurrentRow(3); return 2
@step('film afspelen + balk')
def _():
    w.films.play_selected(); return 4
@step('film-balk knoppen')
def _():
    w.on_single_click()
    for b in w.ctl.findChildren(QToolButton):
        if not b.isVisible() or b in (w.ctl.b_fs, w.ctl.b_home, w.ctl.b_set, w.ctl.b_stop, w.ctl.b_quit): continue
        CUR[0]=f'filmbalk:{b.text()}'; b.click()
    w.ctl.seek.setValue(500); w.ctl._seek_commit(); w.show_context_menu(); return 2
@step('film stoppen')
def _():
    w.ctl.b_stop.click(); return 1
@step('series + aflevering')
def _():
    w.go('series'); return 4
@step('serie kiezen')
def _():
    s=w.series; s.grid.setCurrentRow(1); return 2
@step('serie spelen, volgende, terug')
def _():
    s=w.series
    for i in range(s.season.count()): s.season.setCurrentIndex(i)
    s.play_selected(); return 3
@step('volgende aflevering')
def _():
    w.next_episode(); return 3
@step('home')
def _():
    w.stop_vod(); w.go('home'); w.home.refresh()
    for lw in (w.home.recent, w.home.cont):
        if lw.count(): CUR[0]=f'home:{lw.item(0).text()[:20]}'; (w.home._recent_click if lw is w.home.recent else w.home._cont_click)(lw.item(0))
    return 3
@step('home-tegels')
def _():
    w.exit_player()
    for t in (w.home.t_live, w.home.t_movies, w.home.t_series, w.home.t_recs, w.home.t_search): CUR[0]=f'tegel:{t.title.text()}'; t.on_click()
    return 1
@step('terugkijken')
def _():
    c=w.channels[0]; past=[p for p in w.epg._programmes(c) if p[1].timestamp()<time.time()-3600]
    if past: w.catchup_play(0, past[-1])
    w.restart_current(); return 3
@step('venster-fs, diagnose, groepenbeheer')
def _():
    w.exit_player(); w.toggle_window_fs(); w.toggle_window_fs(); w.copy_diagnosis(); w.manage_groups(); w.open_error_log(); return 1
@step('snel wisselen kijkmodus/pagina')
def _():
    for i in range(6): w.toggle_fullscreen()
    for p in ('home','live','movies','series','recs','live'): w.go(p)
    return 1
def finish():
    print(f'\nSTAPPEN: {len(steps)} | FOUTEN: {len(ERR)}')
    seen=set()
    for where, tb in ERR:
        key=tb.strip().splitlines()[-1]
        if key in seen: continue
        seen.add(key)
        print('\n### in', where); print('\n'.join(tb.strip().splitlines()[-6:]))
    app.quit()
app.exec()
if w.player: w.player.terminate()
