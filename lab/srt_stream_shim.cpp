// Minimal encrypted SRT stream-mode adapter for the loopback-only laboratory.
#include <srt/srt.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <cstring>
#include <cstdint>
#include <syslog.h>

static int options(SRTSOCKET s, const char* key){
    SRT_TRANSTYPE mode=SRTT_LIVE;
    bool no=false, yes=true;
    int keylen=32, connectms=2000, ioms=12000, idlems=4000, payload=1316, reorder=64;
    int64_t maxbw=20*1024*1024;
    struct linger no_linger{0,0};
    if(srt_setsockflag(s,SRTO_TRANSTYPE,&mode,sizeof(mode))<0 ||
       srt_setsockflag(s,SRTO_MESSAGEAPI,&yes,sizeof(yes))<0 ||
       srt_setsockflag(s,SRTO_TSBPDMODE,&no,sizeof(no))<0 ||
       srt_setsockflag(s,SRTO_TLPKTDROP,&no,sizeof(no))<0 ||
       srt_setsockflag(s,SRTO_NAKREPORT,&yes,sizeof(yes))<0 ||
       srt_setsockflag(s,SRTO_PAYLOADSIZE,&payload,sizeof(payload))<0 ||
       srt_setsockflag(s,SRTO_LOSSMAXTTL,&reorder,sizeof(reorder))<0 ||
       srt_setsockflag(s,SRTO_MAXBW,&maxbw,sizeof(maxbw))<0 ||
       srt_setsockflag(s,SRTO_LINGER,&no_linger,sizeof(no_linger))<0 ||
       srt_setsockflag(s,SRTO_CONNTIMEO,&connectms,sizeof(connectms))<0 ||
       srt_setsockflag(s,SRTO_RCVTIMEO,&ioms,sizeof(ioms))<0 ||
       srt_setsockflag(s,SRTO_SNDTIMEO,&ioms,sizeof(ioms))<0 ||
       srt_setsockflag(s,SRTO_PEERIDLETIMEO,&idlems,sizeof(idlems))<0 ||
       srt_setsockflag(s,SRTO_PBKEYLEN,&keylen,sizeof(keylen))<0 ||
       srt_setsockflag(s,SRTO_PASSPHRASE,key,(int)std::strlen(key))<0 ||
       srt_setsockflag(s,SRTO_ENFORCEDENCRYPTION,&yes,sizeof(yes))<0) return -1;
    return 0;
}
static sockaddr_in address(int port){
    sockaddr_in a{};
    a.sin_family=AF_INET;
    a.sin_port=htons(port);
    a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    return a;
}
extern "C" {
int fredo_init(){srt_setloglevel(LOG_ERR);return srt_startup();}
int fredo_cleanup(){return srt_cleanup();}
int fredo_listen(int port,const char* key){
    auto s=srt_create_socket();
    if(s==SRT_INVALID_SOCK)return -1;
    auto a=address(port);
    if(options(s,key)<0 || srt_bind(s,reinterpret_cast<sockaddr*>(&a),sizeof(a))<0 || srt_listen(s,4)<0){srt_close(s);return -1;}
    return s;
}
int fredo_dial(int port,const char* key){
    auto s=srt_create_socket();
    if(s==SRT_INVALID_SOCK)return -1;
    auto a=address(port);
    if(options(s,key)<0 || srt_connect(s,reinterpret_cast<sockaddr*>(&a),sizeof(a))<0){srt_close(s);return -1;}
    return s;
}
int fredo_accept(int s){
    sockaddr_in a{};int n=sizeof(a);
    auto c=srt_accept(s,reinterpret_cast<sockaddr*>(&a),&n);
    if(c==SRT_INVALID_SOCK)return -1;
    int ioms=12000;
    if(srt_setsockflag(c,SRTO_RCVTIMEO,&ioms,sizeof(ioms))<0 ||
       srt_setsockflag(c,SRTO_SNDTIMEO,&ioms,sizeof(ioms))<0){srt_close(c);return -1;}
    return c;
}
int fredo_send(int s,const char* buf,int n){return srt_sendmsg(s,buf,n,-1,true);}
int fredo_recv(int s,char* buf,int n){return srt_recvmsg(s,buf,n);}
int fredo_close(int s){return srt_close(s);}
int fredo_state(int s){return (int)srt_getsockstate(s);}
const char* fredo_error(){return srt_getlasterror_str();}
}
