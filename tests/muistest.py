import os, sys, time, shutil, subprocess
WERK = os.environ.get("ZOOMTV_TESTWERK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "werk"))
os.environ['APPDATA']=os.path.join(WERK,'appdata_muis')
shutil.rmtree(os.environ['APPDATA'], ignore_errors=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import zoomtv as z, ui_theme as T
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, Qt
import locale
app=QApplication(sys.argv); app.setStyle("Fusion"); app.setStyleSheet(T.STYLESHEET); locale.setlocale(locale.LC_NUMERIC,'C')
import mpv
w=z.MainWindow(mpv); w.s.update(source='xtream', xt_server='http://127.0.0.1:8780', xt_user='jan', xt_pass='geheim', start_mode='centered', zoom_default=0)
w.restore_geometry(); w.resize(1900,1000); w.show_initial()
def init(): w.init_player(); w.player['gpu-sw']=True; w.player['ao']='null'
QTimer.singleShot(100, init)
X=lambda *a: subprocess.run(['xdotool',*map(str,a)])
def snap(n): subprocess.run(['import','-window','root',os.path.join(WERK, f'm_{n}.png')]); print('snap',n)
def at(t,f): QTimer.singleShot(int(t*1000), f)
st=lambda: f"balk={w.ctl.isVisible() and not w.ctl._hiding} cursor_weg={w._cursor_hidden} mpv-cursor={w._opt('cursor-autohide')} topnav={w.topnav.isVisible() and not w.topnav._hiding} lijst={w.overlay.isVisible()}"
at(4, lambda: (w.go('live'), w.group.setCurrentIndex(2), w.on_item(w.list.item(1))))
at(7, lambda: (w.enter_player(), X('mousemove', 960, 500)))
at(8.5, lambda: (X('mousemove', 980, 520)))
at(9.5, lambda: (print('1 na bewegen:', st()), snap('1_balk')))
at(14, lambda: print('2 na 4 s stil:', st()))
at(14.5, lambda: X('click', 1))
at(16, lambda: print('3 na enkele klik:', st()))
at(16.5, lambda: X('click', 1))
at(17.6, lambda: print('4 na 2e klik:', st()))
at(18, lambda: (X('click', 2)))
at(18.8, lambda: print('5 middenklik -> gedempt:', w._opt('mute')))
def wheel():
    X('mousemove', 960, 520)
    QTimer.singleShot(400, lambda: None)
at(19, lambda: (X('mousemove', 960, 520), w.on_single_click() if not w.ctl.isVisible() else None))
def wheel2():
    p=w.ctl.chan.mapToGlobal(w.ctl.chan.rect().center()); print('   zendernaam op', p.x(), p.y(), 'huidig', w.channels[w.current].name)
    X('mousemove', p.x(), p.y()); QTimer.singleShot(300, lambda: X('click', 5))
at(19.8, wheel2)
at(21, lambda: print('6 scroll op zendernaam -> nu:', w.channels[w.current].name))
at(20.5, lambda: X('mousemove', 960, 2))
at(21.5, lambda: (print('7 bovenrand:', st()), snap('2_topnav')))
at(22, lambda: X('mousemove', 960, 500))
at(23, lambda: (w.set_superzoom_strength(30), w.set_superzoom_crop(5), print('8 superzoom via schuif:', w.zoom_mode, w.s['superzoom_strength'], w.s['superzoom_crop'], w._sz_a)))
def vod():
    w.exit_player(); w.go('movies')
at(24, vod)
at(28, lambda: (w.films.grid.setCurrentRow(1), w.films.play_selected()))
at(33, lambda: X('mousemove', 900, 600))
at(33.6, lambda: X('mousemove', 920, 610))
def seekclick():
    sl=w.ctl.seek; r=sl.rect(); p=sl.mapToGlobal(r.center()); print('   tijdbalk op', p.x(), p.y(), 'breedte', r.width())
    X('mousemove', p.x(), p.y()); QTimer.singleShot(300, lambda: X('click', 1))
at(34.5, seekclick)
at(36, lambda: (print('9 klik midden tijdbalk -> pos', round(w.prop('time-pos') or 0), 'van', round(w.prop('duration') or 0)), snap('3_vodbalk')))
at(37, lambda: (X('mousemove', 960, 300), QTimer.singleShot(300, lambda: X('click','--repeat',2,'--delay',80,1))))
at(38.5, lambda: (print('10 dubbelklik -> kijkmodus:', w.player_mode, 'pagina', w.page_key()), app.quit()))
app.exec()
if w.player: w.player.terminate()
