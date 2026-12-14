(() => {
 const el = document.querySelector("#silver-flow .gd")
 const $ = selector => el.querySelector(selector)
 const all = selector => Array.from(el.querySelectorAll(selector))
 let stored
 try { stored = localStorage.getItem("silver-theme") } catch {}
 const prefers=window.matchMedia("(prefers-color-scheme: dark)")
 const theme={night:stored==="dark"||(stored!=="light"&&prefers.matches),opacity:60,accent:"#FF2200",show:true,speed:1}
 const wave=$(".g-art canvas")
 const c=wave.getContext("2d")
 const reduce=matchMedia("(prefers-reduced-motion: reduce)")
 const motion=$(".g-motion")
 const tau=Math.PI*2,period=8400
 let playing=!reduce.matches,visible=true,request=0,lastTime=null,clock=0
 let lines=[]
 function measure(){
   const w=wave.clientWidth,h=wave.clientHeight
   if(!w||!h)return
   const density=Math.min(Math.max(1,window.devicePixelRatio||1),2,Math.sqrt(1600000/(w*h)))
   wave.width=Math.round(w*density);wave.height=Math.round(h*density)
   c.setTransform(wave.width/1640,0,0,.91*wave.height/820,0,.081*wave.height)
   const N=Math.round(Math.min(88,Math.max(26,h*.195)))
   const values=theme.night?[195,100,233,141,243,124]:[164,88,65,158,87,54]
   lines=Array.from({length:N},(_,n)=>{
     const t=n/(N-1)
     const a=Math.sin(t*Math.PI)
     const g=c.createLinearGradient(321,0,1640,75)
     for(const [i,x] of [0,.23,.43,.66,.82,1].entries()){
       const v=values[i]+(theme.night?1:-1)*28*Math.sin(i*2.3+t*5.6)
       g.addColorStop(x,"rgb("+v+","+v+","+(v+4)+")")
     }
     return {t,a,g,width:(1.73+1.08*Math.pow(Math.cos(t*Math.PI),2))*Math.min(2.15,330/h+.08)}
   })
   draw()
 }
 function draw(){
   if(!lines.length||!theme.show)return
   const phase=clock*tau/period
   const sin=Math.sin,cos=Math.cos
   c.resetTransform()
   c.clearRect(0,0,wave.width,wave.height)
   c.setTransform(wave.width/1640,0,0,.91*wave.height/820,0,.081*wave.height)
   for(const {t,a,g,width} of lines){
     const u=phase+1.45*t,drift=2*phase-.95*t
     const x1=725+65*t+82*sin(u)+26*sin(drift)
     const y1=445-56*t+83*a+69*sin(drift+.7)+31*cos(u-4.6*t)
     const m1=-163+372*t-312*a-116*cos(drift+.7)+36*sin(u)
     const x2=1240+109*t+96*sin(u-1.15)+28*cos(drift-1.7)
     const y2=170+422*t-96*a+76*sin(drift-1.64)+50*cos(phase-4.5*t)
     const m2=130-240*t+167*a-103*cos(drift-1.64)+26*sin(u-.9)
     const third=(x2-x1)*.418
     c.beginPath()
     c.moveTo(-8,440-133*t+57*a+41*cos(drift-2.1))
     c.bezierCurveTo(310,541-111*t+84*sin(drift+2.9),x1-241,y1-m1,x1,y1)
     c.bezierCurveTo(x1+third,y1+m1*third/241,x2-third,y2-m2*third/205,x2,y2)
     c.bezierCurveTo(x2+148,y2+m2*148/205,1570,415-284*t-95*a+96*sin(drift-3.45),1720,246-108*t+110*sin(drift-4.1)+38*cos(u-2.6))
     c.strokeStyle=g
     c.lineWidth=width*(1+.12*sin(phase-6*t))
     c.globalAlpha=(.42+.55*Math.pow(cos(t*4.3+.24-phase),2))*theme.opacity/100
     c.stroke()
   }
   c.globalAlpha=1
   const glare=clock/period*2%1*2300-330
   const gleam=c.createLinearGradient(glare-290,100,glare+290,0)
   const tone=theme.night?"255,255,255":"13,14,18"
   for(const [stop,opacity] of [[0,0],[.34,.1],[.54,.46],[.79,.09],[1,0]]){
     gleam.addColorStop(stop,"rgba("+tone+","+opacity+")")
   }
   c.globalCompositeOperation="source-atop"
   c.fillStyle=gleam
   c.fillRect(0,0,1640,820)
   c.globalCompositeOperation="source-over"
 }
 function advance(now){
   if(lastTime!==null)clock=(clock+Math.min(Math.max(now-lastTime,0),80)*theme.speed)%period
   lastTime=now
   draw()
   request=requestAnimationFrame(advance)
 }
 function playback(){
   const active=playing&&theme.show&&visible&&!document.hidden
   motion.classList.toggle("still",!playing)
   motion.hidden=!theme.show
   motion.setAttribute("aria-label",playing?"暂停流线动效":"播放流线动效")
   if(active&&!request){lastTime=null;request=requestAnimationFrame(advance)}
   if(!active&&request){cancelAnimationFrame(request);request=0;lastTime=null}
 }
 motion.onclick=()=>{playing=!playing;playback()}
 reduce.addEventListener("change",()=>{playing=!reduce.matches;playback()})
 document.addEventListener("visibilitychange",playback)
 if(window.IntersectionObserver)new IntersectionObserver(entries=>{
   visible=entries[0].isIntersecting;playback()
 }).observe(wave)
 function drawBlanks(){
   const dark=theme.night,red=theme.accent
   const bg=dark?"#111112":"#f7f7f6",ink=dark?"#efefed":"#1b1b1c"
   const mid=dark?"#878789":"#7c7c7f",soft=dark?"#454548":"#c8c8ca"
   for(const canvas of all(".g-blank canvas")){
     const c=canvas.getContext("2d"),download=!!canvas.closest(".g-no-tasks")
     c.setTransform(3,0,0,3,540,300)
     c.clearRect(-180,-100,360,200)
     c.lineJoin=c.lineCap="round"
     const box=(x,y,w,h,r)=>{const p=new Path2D();p.roundRect(x,y,w,h,r);return p}
     const paint=(shape,fill,edge,weight=2.5)=>{
       const p=typeof shape==="string"?new Path2D(shape):shape
       if(fill){c.fillStyle=fill;c.fill(p)}
       if(edge){c.strokeStyle=edge;c.lineWidth=weight;c.stroke(p)}
     }
     const play=(x,y,scale,color)=>{
       c.save();c.translate(x,y);c.scale(scale,scale)
       paint("M-11 -16Q-11 -20 -7 -18L18 -3Q23 0 18 3L-7 18Q-11 20 -11 16Z",color)
       c.restore()
     }
     if(download){
       paint("M-69 12V41Q-69 54 -56 54H56Q69 54 69 41V12",null,soft,3)
       paint("M-69 12H-32L-22 26H22L32 12H69",null,ink,3.2)
       paint("M-69 12L-50 -21Q-47 -26 -40 -26H-24M69 12L50 -21Q47 -26 40 -26H24",null,mid,2.5)
       paint("M0 -57V1M-20 -19L0 1L20 -19",null,red,6.5)
     }else{
       c.save();c.rotate(-.17)
       paint(box(-72,-48,126,84,14),bg,soft,2.6);c.restore()
       c.save();c.rotate(.13)
       paint(box(-54,-48,124,84,14),bg,mid,2.6);c.restore()
       paint(box(-62,-32,124,90,14),bg,ink,3.2)
       play(-2,13,.94,red)
     }
   }
 }
 function design(){
   document.documentElement.style.colorScheme=el.style.colorScheme=theme.night?"dark":"light"
   el.classList.toggle("night",theme.night)
   el.style.setProperty("--red",theme.accent)
   $(".g-theme").setAttribute("aria-label",theme.night?"切换到浅色":"切换到深色")
   $(".g-art").hidden=!theme.show
   drawBlanks()
   measure();playback()
 }
 $(".g-theme").onclick=()=>{theme.night=!theme.night;try{localStorage.setItem("silver-theme",theme.night?"dark":"light")}catch{};design()}
 new ResizeObserver(measure).observe(wave)
 design()
})()
