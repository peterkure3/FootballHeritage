"""Capture the reference UI routes and verify the preserved Developer entry."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time
import xml.etree.ElementTree as ET


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb',type=Path,required=True)
    parser.add_argument('--apk',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--pages',nargs='+',default=['welcome','scores','predictions','best','chat','match','forecast','standings','team','more','developer'],help='Capture only selected routes when resuming an interrupted device check')
    args=parser.parse_args(); args.output.mkdir(parents=True,exist_ok=True)
    def run(*parts):
        result=subprocess.run([str(args.adb),*parts],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90)
        if result.returncode: raise RuntimeError(result.stderr[-2000:])
        return result.stdout.strip()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path=='/api/v1/me/features': body={'features':{'sports':True,'betting':False,'predictions':False}}
            elif self.path=='/api/v1/sports': body={'sports':[{'name':'football','display_name':'Football','icon':'ball','event_count':3,'leagues':[],'active':True}],'total_events':3}
            elif self.path=='/health': body={'status':'healthy'}
            else:self.send_error(404);return
            data=json.dumps(body).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);port=server.server_port
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    remote='/data/local/tmp/fh-design-check.xml'
    report={'passed':False,'reference_data_explicit':True,'routes':[],'cleanup_errors':[]}
    reversed_port=False
    try:
        installed=run('install','-r',str(args.apk.resolve()))
        if 'Success' not in installed: raise RuntimeError(installed)
        if f'tcp:{port}' in run('reverse','--list').split():raise RuntimeError('Port already reversed')
        run('reverse',f'tcp:{port}',f'tcp:{port}');reversed_port=True
        for page in args.pages:
            run('shell','am','start','-S','-W','-n','com.footballheritage.app/.MainActivity','--es','page',page,'--ez','reference_preview','true','--es','backend',f'http://127.0.0.1:{port}')
            time.sleep(1)
            pid=run('shell','pidof','com.footballheritage.app').split()[0]
            ready=False
            for _ in range(8):
                logs=run('logcat','--pid='+pid,'-d','-v','brief')
                if 'FH_GPUI_PANIC' in logs:raise RuntimeError(f'{page}: renderer panic: '+logs[-3500:])
                if 'FH_GPUI_READY' in logs:ready=True;break
                time.sleep(.3)
            if not ready:raise RuntimeError(f'{page}: renderer did not become ready')
            time.sleep(.3)
            image=subprocess.run([str(args.adb),'exec-out','screencap','-p'],capture_output=True,check=True,timeout=20).stdout
            (args.output/f'{page}.png').write_bytes(image)
            run('shell','uiautomator','dump',remote)
            xml=run('shell','cat',remote);(args.output/f'{page}.xml').write_text(xml,encoding='utf-8')
            nodes=list(ET.fromstring(xml).iter('node'))
            if not any(n.get('package')=='com.footballheritage.app' for n in nodes):raise RuntimeError(f'{page}: app is not visible')
            if page=='developer':
                labels={n.get('content-desc') for n in nodes}
                if not {'Open backend preview','Toggle reference design data','Increase native touch count','Search sports'}<=labels:raise RuntimeError('Developer controls are missing')
            (args.output/f'{page}.log').write_text(logs,encoding='utf-8')
            report['routes'].append(page)
            print('Verified '+page,flush=True)
        report['passed']=True
    except Exception as error:
        report['error']=str(error);raise
    finally:
        if reversed_port:
            try:run('reverse','--remove',f'tcp:{port}')
            except Exception:report['cleanup_errors'].append('reverse rule')
        try:run('shell','rm','-f',remote)
        except Exception:report['cleanup_errors'].append('temporary XML')
        server.shutdown();worker.join(timeout=5);server.server_close()
        if report['cleanup_errors']:report['passed']=False
        (args.output/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    if not report['passed']:raise RuntimeError('Design verification failed')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
