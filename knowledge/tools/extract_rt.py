# -*- coding: utf-8 -*-
"""Reflect the v160.7 server into machine-readable facts for knowledge/00-data.

Usage:
    python -u knowledge/tools/extract_rt.py
    python -u knowledge/tools/extract_rt.py --out <directory> --keep-raw

The extractor starts the official v160.7 server through tools/mlogsim.py and
uses its JavaScript console (Rhino) to reflect Vars.content and Vars.state.rules.
Each extraction batch writes JSON directly through FileWriter, independent of
console output ordering (under one second per batch). Python then trims,
normalizes, validates, and writes the tables.

Conventions (see section 8 of knowledge/CONVENTIONS.md): each record has
id/name/src/ver; floats are rounded to 4 decimal places; power is represented
internally in power/tick, with a derived per-second value as well.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))     # knowledge/tools -> repository root
sys.path.insert(0, os.path.join(REPO, "tools"))
import mlogsim as M  # noqa: E402

VER = "v160.7"
SRC_PREFIX = "jar:v160.7#"
EXPECT = {"blocks": 447, "items": 22, "liquids": 11, "units": 70}

JS_LIB = r"""
var CN=function(v){ if(v===null||v===undefined) return null; try{ var c=v.getClass(); if(c.isEnum()) return String(v.name()); }catch(e){} try{ var n=v.name; if(typeof n=='string') return n; }catch(e){} return null; };
var EN=function(v){ try{ var c=v.getClass(); if(c.isEnum()) return String(v.name()); var fs=c.getFields(); for(var i=0;i<fs.length;i++){ var f=fs[i]; if(!java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue; var sv=null; try{ sv=f.get(null); }catch(e){ continue; } if(sv!==null&&v.equals(sv)) return f.getName(); } }catch(e){} return null; };
var R4=function(x){ return Math.round(x*10000)/10000; };
var LEN=function(a){ if(a===null||a===undefined) return 0; try{ var n=a.length; if(typeof n=='number') return n; }catch(e){} try{ var n=a.size; if(typeof n=='number') return n; }catch(e){} return 0; };
var AT=function(a,i){ try{ return a[i]; }catch(e){} try{ return a.get(i); }catch(e){} return null; };
var __setbuf=[];
var __setcons=new JavaAdapter(Packages.arc.func.Cons, { get:function(x){ __setbuf.push(x); } });
var SETLIST=function(set){ __setbuf=[]; try{ if(set!==null&&set!==undefined) set.each(__setcons); }catch(e){} return __setbuf; };
var PRIM=function(v){ if(v===null||v===undefined) return null; var t=typeof v; if(t=='number') return R4(v); if(t=='boolean'||t=='string') return v; return null; };
var Q=function(o,n){ try{ var v=o[n]; if(v===null||v===undefined) return null; var t=typeof v; if(t=='number') return R4(v); if(t=='boolean'||t=='string') return v; var cn=CN(v); if(cn!==null) return cn; var en=EN(v); if(en!==null&&en.length>0) return "enum:"+en; try{ if(v.getClass().isArray()) return "array:"+LEN(v); }catch(e){} return null; }catch(e){ return null; } };
var HIER=function(o){ var a=[]; var c=o.getClass(); while(c!==null){ a.push(String(c.getName())); c=c.getSuperclass(); } return a; };
var HAS=function(a,n){ for(var i=0;i<a.length;i++){ if(a[i]===n) return true; } return false; };
var BID=function(b){ if(b===null||b===undefined) return null; return "b"+String(java.lang.System.identityHashCode(b)); };
var STK=function(a){ var r=[]; var n=LEN(a); for(var i=0;i<n;i++){ var s=AT(a,i); if(s===null) continue; var o={}; try{ o.item=String(s.item.name); }catch(e){ try{ o.liquid=String(s.liquid.name); }catch(e2){ continue; } } try{ o.amount=s.amount; }catch(e){} r.push(o); } return r; };
var CONS=function(c){ var o={cls:String(c.getClass().getSimpleName())}; var fs=c.getClass().getFields();
  for(var i=0;i<fs.length;i++){ var f=fs[i]; if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue; var n=f.getName(); var v=null; try{ v=f.get(c); }catch(e){ continue; } if(v===null) continue;
    var p=PRIM(v); if(p!==null){ o[n]=p; continue; }
    var cn=CN(v); if(cn!==null){ o[n]=cn; continue; }
    var tn=String(v.getClass().getName());
    if(tn.indexOf("mindustry.type.ItemStack")>=0||tn.indexOf("mindustry.type.LiquidStack")>=0||tn.indexOf("mindustry.type.Stack")>=0){ o[n]=STK(v); }
  }
  return o; };
var WF=function(p,s){ var f=new java.io.FileWriter(p); f.write(s); f.close(); return true; };
var WFO=function(p,o){ var s=JSON.stringify(o); if(s===undefined||s===null||s==='') s='{"__err":"undefinable result"}'; return WF(p,s); };
"""


def log(*a):
    print(*a, flush=True)


class Extractor:
    def __init__(self, out_dir, keep_raw=False):
        self.out = out_dir
        self.raw_dir = os.path.join(out_dir, "_raw")
        os.makedirs(self.raw_dir, exist_ok=True)
        self.keep_raw = keep_raw
        self.srv = None
        self.stats = {}

    def start(self):
        t = time.time()
        self.srv = M.Server(M._default_java(), M._default_jar())
        log("[rt] server up in %.2fs (jar=%s)" % (time.time() - t, os.path.basename(M._default_jar())))
        got = self.call("counts", """
        var C=Packages.mindustry.Vars.content;
        return {blocks:C.blocks().size, items:C.items().size, liquids:C.liquids().size,
                units:C.units().size, status:C.statusEffects().size};
        """)
        log("[rt] content counts:", got)
        return got

    def call(self, tag, body, timeout=180):
        path = os.path.join(self.raw_dir, tag + ".json").replace("\\", "/")
        if os.path.exists(path):
            os.remove(path)
        code = JS_LIB + " (function(){ try{ var __r=(function(){ %s })(); WFO('%s', __r); } catch(e){ WFO('%s', {__err:String(e)}); } })();" % (
            " ".join(body.split()), path, path)
        t = time.time()
        try:
            self.srv.js(" ".join(code.splitlines()), timeout=timeout)
        except Exception as e:
            log("[rt] %s: console note: %s" % (tag, str(e).split("tail:")[-1][-300:]))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if os.path.exists(path) and os.path.getsize(path) > 1:
                time.sleep(0.05)
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("extract %s: no output file after %.0fs" % (tag, timeout))
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "__err" in data:
            raise RuntimeError("extract %s failed in JS: %s" % (tag, data["__err"]))
        dt = time.time() - t
        n = len(data) if isinstance(data, list) else 1
        log("[rt] %-10s %5d recs  %5.1fs  %.0fKB" % (tag, n, dt, os.path.getsize(path) / 1024))
        self.stats[tag] = {"n": n, "sec": round(dt, 2), "kb": round(os.path.getsize(path) / 1024, 1)}
        return data

    def extract_blocks(self):
        body = r"""
        var C=Packages.mindustry.Vars.content; var bl=C.blocks(); var its=C.items(); var out=[];
        var POOL=["range","minRange","reload","maxAmmo","ammoPerShot","clipSize","shootCone","inaccuracy",
          "rotateSpeed","targetAir","targetGround","targetBlocks","coolantMultiplier","ammoEjectBack","recoil",
          "recoilTime","shootWarmupSpeed","minWarmup","velocityRnd","reloadWhileCharging",
          "drillTime","tier","hardnessDrillMultiplier","liquidBoostIntensity","warmupSpeed",
          "craftTime","dumpTime","ignoreLiquidFullness","dumpExtraLiquid","outputsLiquid",
          "speed","displayedSpeed","pushUnits","isDuct",
          "powerProduction","powerCapacity","explosionRadius","explosionDamage",
          "heatOutput","heatCapacity","liquidPadding","liquidPressure","coreMerge","chanceDeflect","flashHit",
          "buildTime","buildCostMultiplier","conductivePower","insulated","canOverdrive",
          "isLiquid","shallow","speedMultiplier","dragMultiplier","damageTaken","drownTime"];
        for(var i=0;i<bl.size;i++){
          var b=bl.get(i); var o={}; var h=HIER(b);
          o.n=String(b.name); try{ o.loc=String(b.localizedName); }catch(e){ o.loc=null; }
          o.cls=h[0]; o.hier=h;
          o.cat=Q(b,"category"); o.size=Q(b,"size"); o.health=Q(b,"health"); o.armor=Q(b,"armor");
          o.itemCap=Q(b,"itemCapacity"); o.liqCap=Q(b,"liquidCapacity");
          o.hasPower=Q(b,"hasPower"); o.hasItems=Q(b,"hasItems"); o.hasLiquids=Q(b,"hasLiquids");
          o.rotate=Q(b,"rotate"); o.solid=Q(b,"solid"); o.underBullets=Q(b,"underBullets");
          o.vis=Q(b,"buildVisibility"); o.group=Q(b,"group"); o.priv=Q(b,"privileged");
          o.inEditor=Q(b,"inEditor"); o.placeablePlayer=Q(b,"placeablePlayer");
          o.alwaysReplace=Q(b,"alwaysReplace"); o.rebuildable=Q(b,"rebuildable");
          o.unitCapModifier=Q(b,"unitCapModifier");
          o.req=STK(b.requirements);
          var cs=[]; var cn=LEN(b.consumers);
          for(var j=0;j<cn;j++){ try{ cs.push(CONS(AT(b.consumers,j))); }catch(e){} }
          o.cons=cs;
          var p={};
          for(var k=0;k<POOL.length;k++){ var v=Q(b,POOL[k]); if(v!==null&&v!==undefined) p[POOL[k]]=v; }
          try{ var bi=CN(b.blockedItem); if(bi!==null) p.blockedItem=bi; }catch(e){}
          try{ var st=CN(b.status); if(st!==null) p.status=st; }catch(e){}
          try{ var ld=CN(b.liquidDrop); if(ld!==null) p.liquidDrop=ld; }catch(e){}
          try{ var idd=CN(b.itemDrop); if(idd!==null) p.itemDrop=idd; }catch(e){}
          o.p=p;
          o.outs=STK(b.outputItems); o.outl=STK(b.outputLiquids); o.res=STK(b.results);
          var cp=null;
          try{ var cpx=b.consPower;
            if(cpx!==null&&cpx!==undefined){ cp={cls:String(cpx.getClass().getSimpleName())};
              var fs=cpx.getClass().getFields();
              for(var m=0;m<fs.length;m++){ var f=fs[m];
                if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
                var vv=null; try{ vv=f.get(cpx); }catch(e){ continue; } if(vv===null) continue;
                var pp=PRIM(vv); if(pp!==null) cp[f.getName()]=pp; } } }catch(e){}
          o.cp=cp;
          var am=[];
          for(var k=0;k<its.size;k++){ var it=its.get(k); var bb=null;
            try{ bb=b.ammoTypes.get(it); }catch(e){ bb=null; }
            if(bb!==null&&bb!==undefined){ am.push(String(it.name)+"|"+BID(bb)); } }
          o.ammo=am;
          out.push(o);
        }
        return out;
        """
        return self.call("blocks", body)

    def extract_turrets(self):
        body = r"""
        var C=Packages.mindustry.Vars.content; var bl=C.blocks(); var items=C.items(); var out=[];
        for(var i=0;i<bl.size;i++){
          var b=bl.get(i); var h=HIER(b);
          var isTur=false; var tcls=null;
          for(var q=0;q<h.length;q++){ var hn=h[q]; if(hn.lastIndexOf("Turret")===hn.length-6){ isTur=true; tcls=hn; break; } }
          if(!isTur) continue;
          var o={ n:String(b.name), cls:h[0] };
          o.tclass=tcls; o.kind=String(tcls.split(".").pop()).replace("Turret","").toLowerCase();
          if(o.kind==="") o.kind="base";
          var keys=["range","minRange","reload","maxAmmo","ammoPerShot","clipSize","shootCone","inaccuracy",
            "rotateSpeed","targetAir","targetGround","targetBlocks","coolantMultiplier","ammoEjectBack","recoil",
            "recoilTime","shootWarmupSpeed","minWarmup","velocityRnd","reloadWhileCharging",
            "consumeAmmoOnce","displayAmmoMultiplier","buildTime","itemCapacity","liquidCapacity"];
          for(var k=0;k<keys.length;k++){ var v=Q(b,keys[k]); if(v!==null&&v!==undefined) o[keys[k]]=v; }
          var ammo=[];
          for(var k=0;k<items.size;k++){ var it=items.get(k); var bb=null;
            try{ bb=b.ammoTypes.get(it); }catch(e){ bb=null; }
            if(bb===null||bb===undefined) continue;
            var a={ item:String(it.name), bullet:BID(bb) };
            a.damage=Q(bb,"damage"); a.speed=Q(bb,"speed"); a.lifetime=Q(bb,"lifetime");
            a.ammoMultiplier=Q(bb,"ammoMultiplier"); a.reloadMultiplier=Q(bb,"reloadMultiplier");
            a.status=Q(bb,"status"); a.statusDuration=Q(bb,"statusDuration");
            ammo.push(a);
          }
          o.ammo=ammo;
          var cs=[]; var cn=LEN(b.consumers);
          for(var j=0;j<cn;j++){ try{ cs.push(CONS(AT(b.consumers,j))); }catch(e){} }
          o.cons=cs;
          var cp=null;
          try{ var cpx=b.consPower;
            if(cpx!==null&&cpx!==undefined){ cp={cls:String(cpx.getClass().getSimpleName())};
              var fs=cpx.getClass().getFields();
              for(var m=0;m<fs.length;m++){ var f=fs[m];
                if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
                var vv=null; try{ vv=f.get(cpx); }catch(e){ continue; } if(vv===null) continue;
                var pp=PRIM(vv); if(pp!==null) cp[f.getName()]=pp; } } }catch(e){}
          o.cp=cp;
          out.push(o);
        }
        return out;
        """
        return self.call("turrets", body)

    def extract_bullets(self):
        body = r"""
        var C=Packages.mindustry.Vars.content; var bl=C.blocks(); var un=C.units(); var items=C.items();
        var seen=new java.util.IdentityHashMap(); var out=[];
        var add=function(bb){
          if(bb===null||bb===undefined) return;
          if(seen.containsKey(bb)) return;
          seen.put(bb,bb);
          var o={ id:BID(bb), cls:String(bb.getClass().getName()) };
          o.cname=String(bb.getClass().getSimpleName());
          var keys=["damage","speed","lifetime","drag","pierce","pierceCap","splashDamage","splashDamageRadius",
                    "splashDamagePierce","lightning","lightningDamage","lightningLength","fragBullets","fragAngle",
                    "fragVelocityMin","fragVelocityMax","fragLifeMin","fragLifeMax","width","height","hitSize",
                    "ammoMultiplier","reloadMultiplier","status","statusDuration","collides","collidesAir",
                    "collidesGround","collidesTiles","absorbable","hittable","keepVelocity","range","maxRange",
                    "hitShake","hitUnder","knockback","reflectable","laserAbsorb","pierceArmor","shrinkX","shrinkY",
                    "buildingDamageMultiplier","intervalBullets","intervalBulletInterval","intervalRandomSpread"];
          for(var i=0;i<keys.length;i++){ var v=Q(bb,keys[i]); if(v!==null&&v!==undefined) o[keys[i]]=v; }
          out.push(o);
        };
        for(var i=0;i<bl.size;i++){
          var b=bl.get(i); var h=HIER(b);
          if(!HAS(h,"mindustry.world.blocks.defense.turrets.Turret")) continue;
          for(var k=0;k<items.size;k++){ var it=items.get(k); var bb=null;
            try{ bb=b.ammoTypes.get(it); }catch(e){ bb=null; }
            if(bb!==null&&bb!==undefined) add(bb);
          }
        }
        for(var i=0;i<un.size;i++){
          var u=un.get(i); var wn=LEN(u.weapons);
          for(var j=0;j<wn;j++){ var w=AT(u.weapons,j); if(w===null) continue; try{ add(w.bullet); }catch(e){} }
        }
        return out;
        """
        return self.call("bullets", body)

    def extract_units(self):
        body = r"""
        var C=Packages.mindustry.Vars.content; var un=C.units(); var out=[];
        for(var i=0;i<un.size;i++){
          var u=un.get(i); var o={ n:String(u.name) };
          try{ o.loc=String(u.localizedName); }catch(e){ o.loc=null; }
          o.cls=String(u.getClass().getName());
          var keys=["health","armor","speed","flying","naval","legCount","hitSize","range","maxRange","itemCapacity",
                    "buildSpeed","mineSpeed","mineTier","mineRange","buildRange","canBoost","boostMultiplier","useUnitCap",
                    "targetPriority","targetAir","targetGround","targetBlocks","drag","accel","rotateSpeed","omniMovement",
                    "faceTarget","payloadCapacity","engineSize","engineOffset","lightRadius","squareShape","hidden",
                    "lowAltitude","canDrown","drownTimeMultiplier","crushDamage","hovering","researchCostMultiplier",
                    "ammoCapacity","clipSize","isEnemy","playerControllable","logicControllable","hittable","targetable"];
          for(var k=0;k<keys.length;k++){ var v=Q(u,keys[k]); if(v!==null&&v!==undefined) o[keys[k]]=v; }
          var ws=[]; var wn=LEN(u.weapons);
          for(var j=0;j<wn;j++){
            var w=AT(u.weapons,j); if(w===null) continue;
            var wo={}; try{ wo.name=String(w.name); }catch(e){ wo.name=null; }
            try{ wo.bullet=BID(w.bullet); }catch(e){ wo.bullet=null; }
            var wk=["reload","x","y","inaccuracy","shootCone","alternate","mirror","rotate","rotateSpeed",
                    "layerOffset","recoil","shootWarmupSpeed","minWarmup","warmupMaintainTime","linearWarmup",
                    "alwaysContinuous","continuous","targetInterval","predictTarget","shootStatus","noAttack","velocityRnd"];
            for(var m=0;m<wk.length;m++){ var vv=Q(w,wk[m]); if(vv!==null&&vv!==undefined) wo[wk[m]]=vv; }
            ws.push(wo);
          }
          o.weapons=ws;
          var ab=[]; var an=LEN(u.abilities);
          for(var j=0;j<an;j++){
            var a=AT(u.abilities,j); if(a===null) continue;
            var ao={cls:String(a.getClass().getSimpleName())};
            var fs=a.getClass().getFields();
            for(var m=0;m<fs.length;m++){
              var f=fs[m]; if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
              var n=f.getName(); var v=null; try{ v=f.get(a); }catch(e){ continue; } if(v===null) continue;
              var p=PRIM(v); if(p!==null){ ao[n]=p; continue; }
              var cnn=CN(v); if(cnn!==null){ ao[n]=cnn; continue; }
            }
            ab.push(ao);
          }
          o.abilities=ab;
          var im=[]; try{ var fset=u.getClass().getField("immunities").get(u); var sl=SETLIST(fset); for(var j=0;j<sl.length;j++){ im.push(String(sl[j].name)); } }catch(e){}
          o.immunities=im.sort();
          out.push(o);
        }
        return out;
        """
        return self.call("units", body)

    def extract_meta(self):
        body = r"""
        var C=Packages.mindustry.Vars.content; var out={};
        out.items=[];
        var it=C.items();
        for(var i=0;i<it.size;i++){ var x=it.get(i); var o={n:String(x.name)};
          try{ o.loc=String(x.localizedName); }catch(e){ o.loc=null; }
          var keys=["hardness","cost","flammability","explosiveness","radioactivity","charge","lowPriority",
                    "hidden","alwaysUnlocked","healthScaling","buildable"];
          for(var k=0;k<keys.length;k++){ var v=Q(x,keys[k]); if(v!==null&&v!==undefined) o[keys[k]]=v; }
          try{ o.color=x.color==null?null:x.color.rgba(); }catch(e){}
          try{ o.colorHex=String(x.color.toString()); }catch(e){}
          out.items.push(o);
        }
        out.liquids=[];
        var lq=C.liquids();
        for(var i=0;i<lq.size;i++){ var x=lq.get(i); var o={n:String(x.name)};
          try{ o.loc=String(x.localizedName); }catch(e){ o.loc=null; }
          var keys=["viscosity","heatCapacity","temperature","flammability","explosiveness","coolant","gas",
                    "boilPoint","incinerable","particleSpacing","particleSize","vaporPressure","hidden",
                    "capsParticles","blockReactive","canStayOn"];
          for(var k=0;k<keys.length;k++){ var v=Q(x,keys[k]); if(v!==null&&v!==undefined) o[keys[k]]=v; }
          try{ o.effectCls=x.effect==null?null:String(x.effect.getClass().getName()); }catch(e){}
          try{ o.colorHex=String(x.color.toString()); }catch(e){}
          out.liquids.push(o);
        }
        out.status=[];
        var se=C.statusEffects();
        for(var i=0;i<se.size;i++){ var s=se.get(i); var o={n:String(s.name)};
          try{ o.loc=String(s.localizedName); }catch(e){ o.loc=null; }
          var keys=["damageMultiplier","healthMultiplier","speedMultiplier","reloadMultiplier","buildSpeedMultiplier",
                    "dragMultiplier","disarm","transitionDamage","intervalDamage","intervalDamageTime",
                    "intervalDamagePierce","reactive","effectChance","permanent","show","hidden","applyExtend",
                    "parentizeEffect","parentizeApplyEffect"];
          for(var k=0;k<keys.length;k++){ var v=Q(s,keys[k]); if(v!==null&&v!==undefined) o[keys[k]]=v; }
          try{ o.effect=s.effect==null?null:String(s.effect.getClass().getName()); }catch(e){}
          var ops=[]; try{ var fop=s.getClass().getField("opposites").get(s); var so=SETLIST(fop); for(var j=0;j<so.length;j++){ ops.push(String(so[j].name)); } }catch(e){}
          o.opposites=ops.sort();
          var af=[]; try{ var faf=s.getClass().getField("affinities").get(s); var sa=SETLIST(faf); for(var j=0;j<sa.length;j++){ var ae=sa[j]; af.push(String(ae.name)+"+"+String(R4(ae.damage))); } }catch(e){}
          o.affinities=af.sort();
          try{ o.color=s.color==null?null:s.color.rgba(); }catch(e){}
          out.status.push(o);
        }
        return out;
        """
        return self.call("meta", body)

    def extract_rules(self):
        body = r"""
        var R=Packages.mindustry.Vars.state.rules; var out=[];
        var fs=R.getClass().getFields();
        var def=null; try{ var RC=Packages.mindustry.game.Rules; def=new RC(); }catch(e){ def=null; }
        for(var i=0;i<fs.length;i++){
          var f=fs[i];
          if(java.lang.reflect.Modifier.isStatic(f.getModifiers())) continue;
          var o={ name:String(f.getName()), type:String(f.getType().getSimpleName()) };
          try{ var v=f.get(R); var p=PRIM(v);
            if(p!==null){ o.value=p; }
            else { var cn=CN(v); if(cn!==null) o.value=cn; else { o.value=null; try{ o.valueType=String(v.getClass().getName()); }catch(e){} } }
          }catch(e){ o.value=null; }
          if(def!==null){
            try{ var dv=f.get(def); var dp=PRIM(dv);
              if(dp!==null){ o.default=dp; }
              else { var dcn=CN(dv); if(dcn!==null){ o.default=dcn; } else { o.default=null; try{ o.defaultType=String(dv.getClass().getName()); }catch(e){} } }
            }catch(e){ o.default=null; }
          }
          try{ if(f.getType().isArray()) o.array=true; }catch(e){}
          out.push(o);
        }
        return out;
        """
        return self.call("rules", body)

    def close(self):
        if self.srv is not None:
            try:
                self.srv.close()
            except Exception:
                pass
            self.srv = None


def r4(x):
    if isinstance(x, float):
        return round(x, 4)
    return x


def short_cls(full):
    for p in ("mindustry.world.blocks.", "mindustry.content.", "mindustry.entities.bullet.",
              "mindustry.type.", "mindustry.world."):
        if full.startswith(p):
            return full[len(p):]
    return full


def clean(d):
    out = {}
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, float):
            v = r4(v)
        if isinstance(v, list):
            v = [clean(x) if isinstance(x, dict) else r4(x) for x in v]
            v = [x for x in v if (isinstance(x, (dict, list)) and len(x) > 0) or isinstance(x, (int, float, str, bool))]
            if not v:
                continue
        if isinstance(v, dict):
            v = clean(v)
            if not v:
                continue
        out[k] = v
    return out


BLOCK_TYPED = {
    "turret": ["range", "minRange", "reload", "maxAmmo", "ammoPerShot", "clipSize", "shootCone", "inaccuracy",
               "rotateSpeed", "targetAir", "targetGround", "targetBlocks", "coolantMultiplier", "ammoEjectBack",
               "recoil", "recoilTime", "shootWarmupSpeed", "minWarmup", "velocityRnd", "reloadWhileCharging",
               "ammoItems"],
    "drill": ["drillTime", "tier", "hardnessDrillMultiplier", "liquidBoostIntensity", "blockedItem", "warmupSpeed"],
    "crafter": ["craftTime", "dumpTime", "warmupSpeed", "ignoreLiquidFullness", "dumpExtraLiquid", "outputs",
                "outputLiquids"],
    "separator": ["craftTime", "dumpTime", "results"],
    "conveyor": ["speed", "displayedSpeed", "pushUnits", "isDuct"],
    "generator": ["powerProduction", "explosionRadius", "explosionDamage"],
    "battery": ["powerCapacity"],  # always null in v160.7 reflection; storage is power.capacity
    "heat": ["heatOutput", "warmupSpeed", "craftTime"],
    "liquid": ["liquidPadding", "liquidPressure", "outputsLiquid"],
    "storage": ["coreMerge"],
    "wall": ["chanceDeflect", "flashHit"],
    "floor": ["isLiquid", "shallow", "speedMultiplier", "dragMultiplier", "damageTaken", "drownTime", "status",
              "liquidDrop"],
    "ore": ["itemDrop"],
}

POWER_KEYS = ["usage", "usagePerSecond", "capacity", "buffered", "production"]


def block_types(hier, pool):
    t = []
    hit = lambda *names: any(n in hier for n in names)
    if any(h.endswith("Turret") for h in hier):
        t.append("turret")
    if hit("mindustry.world.blocks.production.Drill"):
        t.append("drill")
    if hit("mindustry.world.blocks.production.Separator"):
        t.append("separator")
    if hit("mindustry.world.blocks.production.GenericCrafter", "mindustry.world.blocks.production.CraftingBlock",
           "mindustry.world.blocks.production.HeatProducer"):
        t.append("crafter")
    if hit("mindustry.world.blocks.distribution.Conveyor", "mindustry.world.blocks.distribution.Duct"):
        t.append("conveyor")
    if hit("mindustry.world.blocks.power.PowerGenerator"):
        t.append("generator")
    if hit("mindustry.world.blocks.power.Battery"):
        t.append("battery")
    if hit("mindustry.world.blocks.liquid.LiquidBlock"):
        t.append("liquid")
    if hit("mindustry.world.blocks.storage.StorageBlock", "mindustry.world.blocks.storage.CoreBlock"):
        t.append("storage")
    if hit("mindustry.world.blocks.defense.Wall"):
        t.append("wall")
    if hit("mindustry.world.blocks.environment.Floor"):
        t.append("floor")
    if hit("mindustry.world.blocks.environment.OreBlock"):
        t.append("ore")
    if "heatOutput" in pool:
        t.append("heat")
    return t


def _num(v):
    return r4(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def build_blocks(raw):
    out = []
    for b in raw:
        p = b.get("p") or {}
        hier = b.get("hier") or [b["cls"]]
        types = block_types(hier, p)
        rec = {
            "id": b["n"], "name": b.get("loc") or b["n"], "src": SRC_PREFIX + b["cls"], "ver": VER,
            "class": short_cls(b["cls"]), "types": types,
            "category": b.get("cat"), "size": b.get("size"), "health": b.get("health"), "armor": b.get("armor"),
            "requirements": b.get("req") or [], "consumers": [],
            "hasPower": b.get("hasPower"), "hasItems": b.get("hasItems"), "hasLiquids": b.get("hasLiquids"),
            "rotate": b.get("rotate"), "solid": b.get("solid"), "underBullets": b.get("underBullets"),
            "itemCapacity": b.get("itemCap"), "liquidCapacity": b.get("liqCap"),
            "buildVisibility": b.get("vis"), "group": b.get("group"), "privileged": b.get("priv"),
            "inEditor": b.get("inEditor"), "placeablePlayer": b.get("placeablePlayer"),
            "alwaysReplace": b.get("alwaysReplace"), "rebuildable": b.get("rebuildable"),
            "unitCapModifier": b.get("unitCapModifier"),
            "buildTime": p.get("buildTime"), "buildCostMultiplier": p.get("buildCostMultiplier"),
        }
        for c in b.get("cons") or []:
            c = dict(c)
            if c.get("cls") == "ConsumePower":
                u = _num(c.get("usage")) or 0.0
                c["usage"] = r4(u)
                c["usagePerSecond"] = r4(u * 60)
                if "capacity" in c:
                    c["capacity"] = _num(c["capacity"])
            c = clean(c)
            if c:
                rec["consumers"].append(c)
        cp = b.get("cp") or {}
        usage = _num(cp.get("usage")) if cp else None
        power = {
            "usage": usage,
            "usagePerSecond": r4(usage * 60) if usage is not None else None,
            "capacity": _num(cp.get("capacity")) if (cp and cp.get("capacity")) else None,
            "buffered": cp.get("buffered") if cp else None,
            "production": _num(p.get("powerProduction")),
        }
        if b.get("hasPower") or any(v is not None for v in power.values()):
            rec["power"] = power
        if b.get("ammo"):
            rec["ammo"] = [{"item": x.split("|")[0], "bullet": x.split("|")[1]} for x in b["ammo"]]
        for t in types:
            for k in BLOCK_TYPED.get(t, []):
                if k == "outputs":
                    rec[k] = b.get("outs") or None
                elif k == "outputLiquids":
                    rec[k] = b.get("outl") or None
                elif k == "results":
                    rec[k] = b.get("res") or None
                elif k == "ammoItems":
                    rec[k] = [x.split("|")[0] for x in (b.get("ammo") or [])] or None
                else:
                    v = p.get(k)
                    rec[k] = _num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
        rec = clean(rec)
        for t in types:
            for k in BLOCK_TYPED.get(t, []):
                rec.setdefault(k, None)
        if "power" in rec:
            for k in POWER_KEYS:
                rec["power"].setdefault(k, None)
        out.append(rec)
    return out

def build_turrets(raw):
    out = []
    keys = ["range", "minRange", "reload", "maxAmmo", "ammoPerShot", "clipSize", "shootCone", "inaccuracy",
            "rotateSpeed", "targetAir", "targetGround", "targetBlocks", "coolantMultiplier", "ammoEjectBack",
            "recoil", "recoilTime", "shootWarmupSpeed", "minWarmup", "velocityRnd", "reloadWhileCharging",
            "consumeAmmoOnce", "displayAmmoMultiplier", "buildTime", "itemCapacity", "liquidCapacity"]
    for t in raw:
        rec = {"id": t["n"], "name": t["n"], "src": SRC_PREFIX + t["cls"], "ver": VER,
               "class": short_cls(t["cls"]), "kind": t.get("kind"),
               "turretClass": short_cls(t.get("tclass") or t["cls"])}
        for k in keys:
            rec[k] = _num(t.get(k)) if isinstance(t.get(k), (int, float)) and not isinstance(t.get(k), bool) else t.get(k)
        ammo = []
        for a in t.get("ammo") or []:
            a = dict(a)
            if a.get("lifetime") and a.get("speed") is not None:
                a["range"] = r4(a["speed"] * a["lifetime"])
                a["rangeDerived"] = True
            ammo.append(clean(a))
        rec["ammo"] = ammo
        rec["consumers"] = [c for c in (clean(x) for x in (t.get("cons") or [])) if c]
        cp = t.get("cp") or {}
        usage = _num(cp.get("usage"))
        if t.get("hasPower") or usage or cp:
            rec["power"] = {"usage": usage, "usagePerSecond": r4(usage * 60) if usage is not None else None,
                            "capacity": _num(cp.get("capacity")) if cp.get("capacity") else None,
                            "buffered": cp.get("buffered")}
        rec = clean(rec)
        for k in keys:
            rec.setdefault(k, None)
        if "power" in rec:
            for k in POWER_KEYS:
                rec["power"].setdefault(k, None)
        out.append(rec)
    return out

def build_bullets(raw):
    out = []
    for b in raw:
        rec = {"id": b["id"], "name": b.get("cname") or b["id"], "alias": None,
               "src": SRC_PREFIX + b["cls"], "ver": VER, "class": short_cls(b["cls"])}
        for k, v in b.items():
            if k in ("id", "cls", "cname"):
                continue
            rec[k] = _num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
        if rec.get("lifetime") and rec.get("speed") is not None:
            rec["range"] = r4(rec["speed"] * rec["lifetime"])
            rec["rangeDerived"] = True
        out.append(clean(rec))
    return out


def link_bullets(blocks, turrets, units, bullets):
    """Fill bullets[].owner/alias and units.weapons[].bulletName from turret ammo + unit weapons."""
    by = {b["id"]: b for b in bullets}
    owners = {}
    for t in turrets:
        for a in t.get("ammo") or []:
            owners.setdefault(a["bullet"], []).append({"type": "turret", "id": t["id"], "via": a["item"]})
    for u in units:
        for i, w in enumerate(u.get("weapons") or []):
            if w.get("bullet"):
                owners.setdefault(w["bullet"], []).append({"type": "unit", "id": u["id"], "via": "weapon%d" % (i + 1)})
    for bid, rec in by.items():
        ow = owners.get(bid, [])
        if ow:
            rec["owner"] = ow[0]["id"]
            rec["ownerType"] = ow[0]["type"]
            rec["alias"] = "%s-%s" % (ow[0]["id"], ow[0]["via"])
            rec["aliases"] = ["%s-%s" % (o["id"], o["via"]) for o in ow]
            rec["owners"] = ow
            rec["name"] = rec["alias"]
    for t in turrets:
        for a in t.get("ammo") or []:
            bb = by.get(a["bullet"])
            a["name"] = (bb.get("alias") or bb.get("name")) if bb else None
    for u in units:
        for w in u.get("weapons") or []:
            bb = by.get(w.get("bullet"))
            w["bulletName"] = (bb.get("alias") or bb.get("name")) if bb else None
    return bullets

def build_units(raw):
    out = []
    for u in raw:
        rec = {"id": u["n"], "name": u.get("loc") or u["n"], "src": SRC_PREFIX + u["cls"], "ver": VER,
               "class": short_cls(u["cls"])}
        for k, v in u.items():
            if k in ("n", "loc", "cls"):
                continue
            rec[k] = v
        rec = clean(rec)
        rec.setdefault("legCount", 0)
        rec["legs"] = bool(rec.get("legCount"))
        rec["legsDerived"] = True
        rec.setdefault("weapons", [])
        rec.setdefault("abilities", [])
        rec.setdefault("immunities", [])
        out.append(rec)
    return out

def build_meta(raw):
    items, liquids, status = [], [], []
    for x in raw["items"]:
        rec = {"id": x["n"], "name": x.get("loc") or x["n"], "src": "jar:v160.7#mindustry.type.Item", "ver": VER}
        for k, v in x.items():
            if k in ("n", "loc"):
                continue
            rec[k] = v
        items.append(clean(rec))
    for x in raw["liquids"]:
        rec = {"id": x["n"], "name": x.get("loc") or x["n"], "src": "jar:v160.7#mindustry.type.Liquid", "ver": VER}
        for k, v in x.items():
            if k in ("n", "loc"):
                continue
            rec[k] = v
        rec = clean(rec)
        if rec.get("effect") is None and rec.get("effectCls"):
            rec["effect"] = rec["effectCls"]
        liquids.append(rec)
    skeys = ["damageMultiplier", "healthMultiplier", "speedMultiplier", "reloadMultiplier", "buildSpeedMultiplier",
             "dragMultiplier", "disarm", "transitionDamage", "intervalDamage", "intervalDamageTime",
             "intervalDamagePierce", "reactive", "effect", "effectChance", "permanent", "show", "hidden", "opposites",
             "affinities", "color"]
    for x in raw["status"]:
        rec = {"id": x["n"], "name": x.get("loc") or x["n"], "src": "jar:v160.7#mindustry.type.StatusEffect", "ver": VER}
        for k, v in x.items():
            if k in ("n", "loc"):
                continue
            rec[k] = v
        rec = clean(rec)
        for k in skeys:
            rec.setdefault(k, None)
        status.append(rec)
    return items, liquids, status

def build_rules(raw):
    out = []
    for x in raw:
        out.append(clean({"id": x["name"], "name": x["name"], "type": x["type"], "value": x.get("value"),
                          "default": x.get("default"), "array": x.get("array"),
                          "src": "jar:v160.7#mindustry.game.Rules", "ver": VER}))
    return out

def coverage(recs, keys):
    n = len(recs)
    return {k: (sum(1 for r in recs if r.get(k) is not None), n) for k in keys}


def compute_coverage(tables):
    """Compute README coverage directly from the extracted table records."""
    blocks = tables["blocks"]
    cov = {
        "blocks": coverage(blocks, ["category", "size", "health", "armor", "requirements", "consumers",
                                    "hasPower", "hasItems", "hasLiquids", "rotate", "solid", "underBullets",
                                    "itemCapacity", "liquidCapacity", "buildVisibility", "group", "privileged",
                                    "inEditor", "placeablePlayer", "alwaysReplace", "rebuildable",
                                    "unitCapModifier", "buildTime", "power"]),
        "turrets": coverage(tables["turrets"], ["range", "reload", "maxAmmo", "ammo", "targetAir", "targetGround",
                                                "shootCone", "inaccuracy", "rotateSpeed", "coolantMultiplier",
                                                "ammoEjectBack", "minRange", "ammoPerShot", "clipSize", "recoil",
                                                "shootWarmupSpeed", "power"]),
        "bullets": coverage(tables["bullets"], ["damage", "speed", "lifetime", "drag", "pierce", "pierceCap",
                                                "splashDamage", "splashDamageRadius", "lightning", "lightningDamage",
                                                "fragBullets", "width", "height", "hitSize", "ammoMultiplier",
                                                "reloadMultiplier", "status", "statusDuration", "collidesAir",
                                                "collidesGround", "absorbable", "hittable", "keepVelocity", "range",
                                                "owner", "alias"]),
        "units": coverage(tables["units"], ["health", "armor", "speed", "flying", "naval", "legCount", "legs", "hitSize",
                                            "range", "maxRange", "itemCapacity", "buildSpeed", "mineSpeed", "mineTier",
                                            "buildRange", "canBoost", "boostMultiplier", "useUnitCap", "targetPriority",
                                            "abilities", "immunities", "weapons"]),
        "liquids": coverage(tables["liquids"], ["viscosity", "heatCapacity", "temperature", "flammability", "explosiveness",
                                                "coolant", "effect", "gas", "boilPoint", "incinerable", "blockReactive"]),
        "items": coverage(tables["items"], ["hardness", "cost", "flammability", "explosiveness", "radioactivity", "charge",
                                            "lowPriority", "color"]),
        "status": coverage(tables["status"], ["damageMultiplier", "healthMultiplier", "speedMultiplier", "reloadMultiplier",
                                              "buildSpeedMultiplier", "dragMultiplier", "disarm", "transitionDamage",
                                              "intervalDamage", "intervalDamageTime", "reactive", "effect", "opposites",
                                              "affinities"]),
        "rules": coverage(tables["rules"], ["value", "default"]),
    }
    for table_type, keys in BLOCK_TYPED.items():
        cov["blocks_" + table_type] = coverage(
            [record for record in blocks if table_type in (record.get("types") or [])],
            keys,
        )
    return cov


def write_json(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    return os.path.getsize(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "00-data"))
    ap.add_argument("--keep-raw", action="store_true")
    args = ap.parse_args()
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    ex = Extractor(out_dir, keep_raw=args.keep_raw)
    t_all = time.time()
    try:
        counts = ex.start()
        bad = {k: (counts.get(k), v) for k, v in EXPECT.items() if counts.get(k) != v}
        if counts.get("status") is None:
            bad["status"] = (None, "?")
        if bad:
            raise SystemExit("content counts mismatch: %s" % bad)
        blocks_raw = ex.extract_blocks()
        turrets_raw = ex.extract_turrets()
        bullets_raw = ex.extract_bullets()
        units_raw = ex.extract_units()
        meta_raw = ex.extract_meta()
        rules_raw = ex.extract_rules()
    finally:
        ex.close()

    blocks = build_blocks(blocks_raw)
    turrets = build_turrets(turrets_raw)
    bullets = build_bullets(bullets_raw)
    units = build_units(units_raw)
    items, liquids, status = build_meta(meta_raw)
    rules = build_rules(rules_raw)
    bullets = link_bullets(blocks, turrets, units, bullets)

    checks = [("items", len(items), 22), ("liquids", len(liquids), 11),
              ("blocks", len(blocks), 447), ("units", len(units), 70),
              ("status", len(status), counts.get("status"))]
    errs = [(n, got, want) for (n, got, want) in checks if want is not None and got != want]
    if errs:
        raise SystemExit("record count mismatch: %s" % errs)
    if not turrets:
        raise SystemExit("no turret extracted")

    sizes = {}
    for name, obj in (("blocks", blocks), ("turrets", turrets), ("bullets", bullets), ("units", units),
                      ("items", items), ("liquids", liquids), ("status", status), ("rules", rules)):
        sizes[name + ".json"] = write_json(os.path.join(out_dir, name + ".json"), obj)

    if sizes["blocks.json"] > 900 * 1024:
        log("[!] blocks.json %.0fKB exceeds the 900KB target" % (sizes["blocks.json"] / 1024))

    cov = compute_coverage({
        "blocks": blocks,
        "turrets": turrets,
        "bullets": bullets,
        "units": units,
        "liquids": liquids,
        "items": items,
        "status": status,
        "rules": rules,
    })

    gen_time = time.strftime("%Y-%m-%d %H:%M:%S")
    total = sum(sizes.values())
    elapsed = time.time() - t_all
    log("[rt] total %.0fKB  elapsed %.1fs" % (total / 1024, elapsed))
    for k, v in sizes.items():
        log("  %-14s %7.0fKB" % (k, v / 1024))

    nc = {"blocks": len(blocks), "turrets": len(turrets), "bullets": len(bullets), "units": len(units),
          "items": len(items), "liquids": len(liquids), "status": len(status), "rules": len(rules)}
    write_readme(out_dir, sizes, cov, nc, gen_time, elapsed)
    log("[rt] README.md written; tables in", out_dir)
    return 0


def write_readme(out_dir, sizes, cov, nc, gen_time, elapsed):
    BT = chr(96)
    L = []
    A = L.append
    A("# 00-data — v160.7 machine-readable fact tables")
    A("")
    A("Generated by reflecting the **official v160.7 server JAR** through " + BT + "knowledge/tools/extract_rt.py" + BT +
      " (" + BT + "out/_server160.jar" + BT + " + jre21 headless). **Do not edit this generated file by hand.**")
    A("")
    A("To regenerate: " + BT + "python -u knowledge/tools/extract_rt.py" + BT +
      " (server startup: 2–8s; full extraction: 5–40s; this run: %.1fs)." % elapsed)
    A("")
    A("| File | Records | Size | Source |")
    A("|---|---|---|---|")
    srcmap = {
        "blocks.json": "All Vars.content.blocks() entries (447)",
        "turrets.json": "Blocks whose class hierarchy includes *Turret (31; matches the turret type count in blocks.json)",
        "bullets.json": "BulletType records from turret ammoTypes and unit weapons (deduplicated with IdentityHashMap)",
        "units.json": "All Vars.content.units() entries (70)",
        "items.json": "All Vars.content.items() entries (22)",
        "liquids.json": "All Vars.content.liquids() entries (11)",
        "status.json": "All Vars.content.statusEffects() entries (23)",
        "rules.json": "All public instance fields in Vars.state.rules plus new Rules() defaults",
    }
    for k in ["blocks.json", "turrets.json", "bullets.json", "units.json", "items.json", "liquids.json",
              "status.json", "rules.json"]:
        key = k.replace(".json", "")
        A("| " + BT + k + BT + " | " + str(nc[key]) + " | %.0fKB | " % (sizes[k] / 1024) + srcmap[k] + " |")
    A("")
    A("## Conventions shared by all tables")
    A("")
    A("- Every record includes " + BT + "id" + BT + " (the in-game kebab-case ID, equal to the " + BT + "name" + BT + " field), " + BT + "name" + BT +
      " (the English name; units, items, liquids, and statuses use the en localizedName), " + BT + "src" + BT + " (" + BT +
      "jar:v160.7#<fully-qualified Java class name>" + BT + "; " + BT + "$<n>" + BT + " in a class name denotes an anonymous inner class), and " + BT + "ver" + BT +
      " (fixed at " + BT + "v160.7" + BT + ").")
    A("- **Floats are rounded to 4 decimal places** (for example, the JAR value 2.700000047683716 is written as 2.7).")
    A("")
    A("### Units (raw JAR values → game units; conversions follow the v159.3 source tree, the semantic authority)")
    A("")
    A("| Quantity | Table fields | JAR unit | Conversion | Source |")
    A("|---|---|---|---|---|")
    A("| World units | — | 1 tile = **8** world units | tiles = v / 8 | " + BT + "core/src/mindustry/Vars.java:135" + BT + " (tilesize = 8) |")
    A("| Time/progress | reload, lifetime, craftTime, drillTime, statusDuration | **ticks** | seconds = v / 60 | " + BT + "core/src/mindustry/world/blocks/defense/turrets/Turret.java:183" + BT + " |")
    A("| Power | usage, production, capacity | **power/tick** | /s = v × 60 | " + BT + "ConsumePower.usage" + BT + " is settled by the power grid each tick |")
    A("| Turret range | range in blocks/turrets | world units | tiles = range / 8 | " + BT + "core/src/mindustry/world/blocks/defense/turrets/Turret.java:421" + BT + " (range() = (range+…) / tilesize) |")
    A("| Projectile speed | bullet speed | **world units/tick** | tiles/s = v × 60 / 8 | " + BT + "core/src/mindustry/entities/bullet/BulletType.java:439" + BT + " (range() = speed × lifetime) |")
    A("| Projectile range | bullet range | world units | tiles = range / 8 | Same source as above |")
    A("| Unit speed | unit speed | **world units/tick** | tiles/s = v × 60 / 8 | " + BT + "core/src/mindustry/type/UnitType.java:791,1441" + BT + " (speed*60f/tilesize) |")
    A("| Unit range | unit range / maxRange | world units | tiles = v / 8 | " + BT + "core/src/mindustry/type/UnitType.java:794" + BT + " |")
    A("| Unit size | hitSize | world units | blocks = v / 8 | " + BT + "core/src/mindustry/type/UnitType.java:792" + BT + " |")
    A("| **Item consumption/output** | " + BT + "consumers[].items[].amount" + BT + ", " + BT + "outputs[].amount" + BT + " | **amount per completed craft** | /s = v × (60 / craftTime) | " + BT + "ConsumeItems" + BT + " / " + BT + "offload()" + BT + " settle when " + BT + "craft()" + BT + " completes |")
    A("| **Liquid consumption/output** | " + BT + "consumers[].liquids[].amount" + BT + ", " + BT + "outputLiquids[].amount" + BT + " | **per tick (independent of craftTime)** | /s = v × 60 | " + BT + "GenericCrafter.java:242-246" + BT + " (" + BT + "handleLiquid(amount × getProgressIncrease(1f))" + BT + "), " + BT + "BuildingComp.java:1209" + BT + " (" + BT + "1f/baseTime × edelta()" + BT + ") |")
    A("| **Pump output** | " + BT + "pumpAmount" + BT + " on pump-type blocks | **per tick, per tile** | whole-building /s = v × 60 × effective tile count (" + BT + "Pump" + BT + "); " + BT + "SolidPump" + BT + " / " + BT + "Fracker" + BT + " do not scale by tile count | " + BT + "Pump.java:162" + BT + " (" + BT + "amount × pumpAmount × edelta" + BT + ", where amount is the effective water-tile count), " + BT + "SolidPump.java:127" + BT + " |")
    A("")
    A("Validation examples: duo range=160 → 20 tiles; duo-copper bullet speed=2.5 × lifetime=70 → 175 units → 21.9 tiles; dagger speed=0.5 → 3.75 tiles/s, maxRange=146 → 18.25 tiles, and hitSize=8 → 1 tile.")
    A("")
    A("- " + BT + "itemCapacity" + BT + " is a count of items; " + BT + "liquidCapacity" + BT + " remains in raw liquid units (no conversion).")
    A("- Keys whose values are " + BT + "null" + BT + " are **omitted**, except for fields required by a type allowlist. Allowlisted keys **are always present** and are " +
      BT + "null" + BT + " when unavailable, so downstream code can read " + BT + "rec[\"craftTime\"]" + BT + " without checking whether the key exists.")
    A("")
    A("## blocks.json")
    A("")
    A("### Stable contract fields (present on all 447 records)")
    A("")
    A(BT + "category" + BT + ", size (tiles), health, armor, " + BT + "requirements[].{item,amount}" + BT + ", " +
      BT + "consumers[]" + BT + ", hasPower/hasItems/hasLiquids, rotate/solid/underBullets, itemCapacity/liquidCapacity, " +
      "buildVisibility/group/privileged/inEditor/placeablePlayer/alwaysReplace/rebuildable/unitCapModifier, " +
      "buildTime (ticks), buildCostMultiplier, " + BT + "types[]" + BT + " (type tags in this table; present on 255/447 records. The remaining 192 walls, plants, rocks, decorations, and similar blocks have no classifiable type and therefore omit this field), " +
      BT + "ammo[]" + BT + " (turrets only: " + BT + "{item,bullet}" + BT + "; bullet points to an ID in bullets.json).")
    A("")
    A(BT + "consumers[]" + BT + " uses " + BT + "{cls,...}" + BT + ". **ConsumePower always includes " + BT + "usage" + BT +
      " (power/tick) and " + BT + "usagePerSecond" + BT + " (/s)**; ConsumeItems and ConsumeLiquid include " + BT +
      "items[]/liquids[]" + BT + " stacks.")
    A("")
    A("### power object (present when hasPower is true, or on generators/batteries)")
    A("")
    A(BT + "power = {usage, usagePerSecond, capacity, buffered, production}" + BT + " always contains all 5 keys (using " +
      BT + "null" + BT + " when a value is unavailable). " + BT + "usage" + BT + " is measured in power/tick; " + BT + "capacity" + BT + " is battery storage (for example, battery=" +
      BT + "capacity:4000, buffered:true" + BT + "); " + BT + "production" + BT + " is measured in power/tick.")
    A("")
    A("### Type-specific field allowlists (fields are included based on " + BT + "types[]" + BT + "; unavailable values are null)")
    A("")
    A("| Type | Fields (actual v160.7 field names) |")
    A("|---|---|")
    for tname, keys in BLOCK_TYPED.items():
        A("| " + tname + " | " + ", ".join(keys) + " |")
    A("")
    A("Values come from the same-named JAR fields; " + BT + "outputs" + BT + "=" + BT + "outputItems[]" + BT + ", " + BT + "outputLiquids" + BT +
      "=" + BT + "outputLiquids[]" + BT + ", and " + BT + "results" + BT + " is the Separator output pool; " + BT +
      "ammoItems" + BT + " lists accepted turret ammo items. Reflection always returns " + BT + "null" + BT + " for " + BT + "ignoreLiquidFullness" + BT + " (merged into other mechanics in v160), and " + BT + "powerCapacity" + BT + " (v160 batteries do not have this field; use " + BT + "power.capacity" + BT + "). " + BT + "displayedSpeed" + BT + " is readable only on conveyors (conveyor=8, titanium-conveyor=10); other types return null.")
    A("**The allowlist is a union of fields**: a field absent from a record is " + BT + "null" + BT + " (for example, parallax has no reload). In v160.7, the turret base class is " + BT + "BaseTurret" + BT + "; parallax, segment, repair-point, repair-turret, and build-tower are outside the " + BT + "Turret" + BT + " branch but still have the " + BT + "turret" + BT + " type.")
    A("")
    A("**Best-effort fields** (not guaranteed by reflection): " + BT + "status/liquidDrop/blockedItem/itemDrop" + BT +
      " (enum/content references, omitted when unavailable), and extra fields on floor/wall types.")
    A("")
    A("## turrets.json")
    A("")
    A("**31 records** (the number of blocks whose " + BT + "types" + BT + " includes " + BT + "turret" + BT + " in blocks.json). " + BT + "kind" + BT + " values: " + BT + "item" + BT + " (item-ammo turrets with nonempty ammo[]), " + BT + "liquid" + BT + " (liquid turrets), " + BT + "power/laser/continuous/continuousliquid" + BT + " (energy classes; see power.usage for consumption), " + BT + "tractorbeam" + BT + " (parallax), " + BT + "pointdefense" + BT + " (segment), " + BT + "build" + BT + " (build-tower), and " + BT + "repair" + BT + " (repair-point and repair-turret, with no range or reload cycle). " + BT + "turretClass" + BT + " is the simple class name found in the inheritance chain (for example, " + BT + "defense.turrets.ItemTurret" + BT + ").")
    A("")
    A("Fields: range (world units; ÷8 = tiles), minRange, reload (ticks), maxAmmo, ammoPerShot, clipSize, " + BT + "shootCone" + BT + " (degrees), inaccuracy (degrees), rotateSpeed (degrees/tick), targetAir/targetGround/targetBlocks, " +
      "coolantMultiplier, ammoEjectBack, recoil, recoilTime, shootWarmupSpeed, minWarmup, velocityRnd, " +
      "reloadWhileCharging, consumeAmmoOnce, displayAmmoMultiplier, buildTime, and power{...} (see the power object above).")
    A("")
    A(BT + "ammo[]" + BT + " has one record per accepted ammo item: " + BT + "{item, bullet, name, damage, speed, lifetime, range, ammoMultiplier, reloadMultiplier, status, statusDuration}" + BT +
      ". " + BT + "bullet" + BT + " is the key in bullets.json, and " + BT + "name" + BT + " is a human-readable alias (for example, " + BT +
      "duo-copper" + BT + "). When " + BT + "range" + BT + " is derived from speed*lifetime, it is marked with " + BT + "rangeDerived:true" + BT + ".")
    A("")
    A("## bullets.json")
    A("")
    A("137 records (deduplicated by identity). " + BT + "id = b<identityHashCode>" + BT + " is a stable key **within one run only** (it is unstable across runs, so do not compare it between runs); " +
      BT + "alias" + BT + " = " + BT + "<owner>-<ammo-item|weaponN>" + BT + "; " +
      BT + "owner/ownerType/owners[]" + BT + " records every reference (turret ammo or unit weapon). When an owner exists, " + BT + "name" + BT +
      " equals the alias; otherwise it is the Java anonymous-class simple name.")
    A("")
    A("Fields: damage/speed (world units/tick; ×60÷8 = tiles/s)/lifetime (ticks)/drag/pierce/pierceCap/splashDamage/splashDamageRadius/" +
      "splashDamagePierce/lightning/lightningDamage/lightningLength/fragBullets/fragAngle/fragVelocityMin/fragVelocityMax/" +
      "width/height/hitSize/ammoMultiplier/reloadMultiplier/status/statusDuration/collides/collidesAir/collidesGround/" +
      "absorbable/hittable/keepVelocity/range/hitShake/hitUnder/knockback/reflectable/laserAbsorb/pierceArmor/" +
      "buildingDamageMultiplier/intervalBullets/intervalBulletInterval.")
    A("")
    A("## units.json")
    A("")
    A("70 records. health/armor/speed (world units/tick; ×60÷8 = tiles/s)/flying/naval/legCount/hitSize (÷8 = blocks)/range and maxRange (÷8 = tiles)/itemCapacity/" +
      "buildSpeed/mineSpeed/mineTier/mineRange/buildRange/canBoost/boostMultiplier/useUnitCap/targetPriority/" +
      "targetAir/targetGround/targetBlocks/drag/accel/rotateSpeed/payloadCapacity/engineSize/engineOffset/" +
      "researchCostMultiplier/ammoCapacity/clipSize, and more.")
    A("")
    A("- " + BT + "weapons[]" + BT + " = " + BT + "{name, bullet, bulletName, reload, x, y, inaccuracy, shootCone, alternate, mirror, ...}" + BT +
      "; bullet points to an ID in bullets.json, and bulletName is a readable alias.")
    A("- " + BT + "abilities[]" + BT + " = " + BT + "{cls, <public scalar fields of the Ability subclass>}" + BT + ".")
    A("- " + BT + "immunities[]" + BT + " = an array of status names (reflected from " + BT + "java.util.Set<StatusEffect>" + BT + ").")
    A("- " + BT + "legs" + BT + " is a **derived** field (" + BT + "legCount > 0" + BT + "), marked with " + BT + "legsDerived:true" + BT +
      ". UnitType in v160.7 has no boolean " + BT + "legs" + BT + " field, so do not treat it as a raw value. For crawlers, " + BT + "legCount>0 && !flying && !naval" + BT + " is a more accurate test.")
    A("- v160.7 has no " + BT + "isCounted" + BT + " field; use " + BT + "useUnitCap" + BT + " to determine whether a unit consumes the unit cap.")
    A("")
    A("## liquids.json / items.json / status.json")
    A("")
    A("liquids (11): viscosity/heatCapacity/temperature/flammability/explosiveness/coolant/gas/boilPoint/incinerable/" +
      "blockReactive/canStayOn/particleSpacing/effectCls/colorHex; " + BT + "effect" + BT + " and " + BT + "effectCls" + BT + " have the same value (the full Effect class name, not an instance summary).")
    A("")
    A("items (22): hardness/cost/flammability/explosiveness/radioactivity/charge/lowPriority/color (ARGB int)/" +
      "colorHex/healthScaling/hidden/alwaysUnlocked/buildable.")
    A("")
    A("status (23): damageMultiplier/healthMultiplier/speedMultiplier/reloadMultiplier/buildSpeedMultiplier/" +
      "dragMultiplier/disarm/transitionDamage/" + BT + "intervalDamage/intervalDamageTime/intervalDamagePierce" + BT +
      "/reactive/effect/effectChance/permanent/show/hidden/opposites[]/affinities[]/color.")
    A("")
    A("**Note:** StatusEffect in v160.7 has no " + BT + "category/duration/interval" + BT + " fields (an older version of this document followed v159); periodic damage is described by " + BT + "intervalDamage*" + BT + ". " + BT + "opposites/affinities" + BT + " are " + BT + "arc.struct.ObjectSet" + BT + " (only " + BT + "size" + BT + " and " + BT + "each(Cons)" + BT + " are available; in Rhino, collect elements by implementing a " + BT + "Cons" + BT + " callback with " + BT + "JavaAdapter" + BT + "). Elements are StatusEffect values: opposites stores names only, while affinities stores " + BT + "status-name+damage" + BT + " (the weight comes from the StatusEffect " + BT + "damage" + BT + " field). Entries are sorted for easier diffing. Measured examples: " + BT + "burning" + BT + " opposites=[freezing,wet], affinities=[tarred+0]; " + BT + "tarred" + BT + " affinities=[burning+0.167, melting+0.3].")
    A("")
    A("## rules.json")
    A("")
    A("118 records = every public instance field of " + BT + "mindustry.game.Rules" + BT + " (one record per field, not one record per Rules object). In " +
      BT + "name/type/value/default" + BT + ", " + BT + "value" + BT + " is the runtime value in the headless server's " + BT +
      "Vars.state.rules" + BT + ", and " + BT + "default" + BT + " is the default from " + BT + "new Rules()" + BT + ". " +
      "**This table records fields and values only; see the 05-campaign / 07-rules articles for semantic explanations.**")
    A("")
    A("Scalar coverage is " + BT + "value 92/118" + BT + " and " + BT + "default 93/118" + BT + "; the remaining 26 fields are objects, collections, or null by default (" + BT +
      "teams" + BT + ", " + BT + "attributes" + BT + ", " + BT + "spawns/loadout/weather/ambientMusic/darkMusic" + BT + " (Seq), " + BT +
      "bannedBlocks/bannedUnits/revealedBlocks/researched/objectiveFlags" + BT + " (ObjectSet), " + BT + "blockLimits" + BT + ", " + BT +
      "objectives" + BT + ", " + BT + "tags" + BT + ", staticColor/dynamicColor/ambientLight/cloudColor, 4 strings (modeName/mission/customBackgroundCallback/backgroundTexture), and " + BT +
      "planet/planetBackground/sector" + BT + "). This table records their " + BT + "type" + BT + " without expanding them; check a save or the 05-campaign articles for concrete values.")
    A("")
    A("## Cross-table lookup example")
    A("")
    A("Look up a turret's full profile by joining its allowlisted fields from blocks.json, ammo mapping from turrets.json, and projectile data from bullets.json:")
    A("")
    A(BT * 3 + "python")
    A("import json")
    A("D = 'knowledge/00-data/'")
    A("blocks = {b['id']: b for b in json.load(open(D + 'blocks.json', encoding='utf-8'))}")
    A("turrets = {t['id']: t for t in json.load(open(D + 'turrets.json', encoding='utf-8'))}")
    A("bullets = {b['id']: b for b in json.load(open(D + 'bullets.json', encoding='utf-8'))}")
    A("b, t = blocks['duo'], turrets['duo']")
    A("print(b['category'], b['size'], b['health'], b['range'] / 8, 'tiles', b['reload'], 'ticks', b['power'])   # blocks.json already has the turret fields")
    A("for a in t['ammo']:")
    A("    print(a['item'], bullets[a['bullet']]['damage'], bullets[a['bullet']]['speed'] * 60 / 8, 'tiles/s')")
    A(BT * 3)
    A("")
    A("Filter blocks by type: " + BT + "[b for b in blocks if 'crafter' in b['types']]" + BT + "; " +
      "look up craft time: " + BT + "blocks['graphite-press']['craftTime']" + BT + " (ticks; divide by 60 for seconds).")
    A("")
    A("## Record counts and coverage")
    A("")
    A("Exact record counts: blocks=%d, turrets=%d, bullets=%d, units=%d, items=%d, liquids=%d, status=%d, rules=%d." % (
        nc["blocks"], nc["turrets"], nc["bullets"], nc["units"], nc["items"], nc["liquids"], nc["status"], nc["rules"]))
    A("")
    A("| Table | Field | Present / total |")
    A("|---|---|---|")
    for tname in ["blocks", "turrets", "bullets", "units", "liquids", "items", "status", "rules"]:
        for k, (c, n) in cov[tname].items():
            A("| %s | %s | %d/%d |" % (tname, k, c, n))
    A("")
    A("The rules value/default counts are below 118/118 because 26 object/collection fields default to null; only their type is recorded. See the rules.json section.")
    A("")
    A("The " + BT + "types" + BT + " field covers 255/447 blocks. The other 192 are static walls (such as stone-wall), plants, rocks, decorations, and similar blocks with no classifiable type field in v160.7; they still have every field listed under “Stable contract fields.” The " + BT + "ammo" + BT + " field appears only on turrets (those whose " + BT + "types" + BT + " includes " + BT + "turret" + BT + ").")
    A("")
    A("### blocks.json allowlist coverage by type (within that type)")
    A("")
    A("| Type | Records | Fields: present / total |")
    A("|---|---|---|")
    for tname in BLOCK_TYPED:
        key = "blocks_" + tname
        if key not in cov:
            continue
        n = max((v[1] for v in cov[key].values()), default=0)
        parts = ["%s %d/%d" % (k, c, nn) for k, (c, nn) in cov[key].items()]
        A("| " + tname + " | " + str(n) + " | " + "; ".join(parts) + " |")
    A("")
    A("## Known limits")
    A("")
    A("- JAR reflection provides **base values from the code**, not values active at runtime (range can change with overdrive, coolant, or other bonuses; craftTime can also change with overdrive).")
    A("- IDs in bullets.json are identity hashes and are **valid only within the current run**. Do not use them in articles; cite the " + BT +
      "alias" + BT + " instead (for example, " + BT + "duo-copper" + BT + ").")
    A("- The rules.json value comes from the headless server's default state, not from a particular save.")
    A("- Content added in v160.x is absent from the v159.3 source tree, so this table does not add source line numbers for it. JAR reflection is authoritative for class hierarchy differences (such as " + BT + "BaseTurret" + BT + "); see the 01–08 articles for semantic and S-level evidence.")
    A("- Reflection covers public fields only. Public no-argument getters are not included, nor are private/protected fields such as some internal timers.")
    A("")
    A("## Source-derived table " + BT + "turret_shots.json" + BT + " (not JAR reflection)")
    A("")
    A("In the repository, " + BT + "turret_shots.json" + BT + " (28 records) is a separately generated companion table, not an output of " + BT + "extract_rt.py" + BT + "; it is derived from the v159.3 source tree.")
    A("")
    A("- **Why it is needed:** JAR reflection sees fields only. " + BT + "ShootPattern.shots" + BT + " (shots per trigger) lives inside the pattern object and is absent from " + BT + "turrets.json" + BT + ". Omitting it understates displayed DPS by these factors: salvo/ripple/swarmer/disperse ×4, fuse ×3, smite ×5, diffuse ×15.")
    A("- **Fields:** " + BT + "id" + BT + " / " + BT + "name" + BT + " / " + BT + "src" + BT + " (" + BT + "Mindustry-Source/.../Blocks.java:<line>" + BT + ") / " + BT + "ver" + BT + " (" + BT + "v159.3" + BT + ") / " + BT + "class" + BT + " / " + BT + "shots" + BT + " / " + BT + "pattern" + BT + " / " + BT + "barrels" + BT + " / " + BT + "shotDelay" + BT + " / " + BT + "firstShotDelay" + BT + " / " + BT + "evidence[]" + BT + " (line number plus the token that must appear on that line).")
    A("- **Semantics:** " + BT + "shots" + BT + " = " + BT + "ShootPattern.shots" + BT + " (default 1, " + BT + "ShootPattern.java:9" + BT + "); " + BT + "ShootSpread(3,20f)" + BT + " sets " + BT + "shots" + BT + " directly. **" + BT + "ShootAlternate" + BT + " only alternates barrels; it does not add shots** (Duo's three barrels still fire 1 shot per trigger). " + BT + "barrels" + BT + " is the barrel count, not the shot count. " + BT + "shotDelay" + BT + " is the interval between multiple shots within one trigger (ticks).")
    A("- **Coverage:** all 28 attack turrets are included; utility turrets (" + BT + "build-tower" + BT + " / " + BT + "repair-point" + BT + " / " + BT + "repair-turret" + BT + ") are excluded.")
    A("- **Evidence strength:** conf = S (source line numbers for each row). The v159.3 source tree is the semantic authority. The assumption that runtime patterns behave the same in v160.7 is **untested** and is a disclosed evidence gap; if a discrepancy is found later, observed behavior takes precedence.")
    A("- **Generate/validate:** " + BT + "python -X utf8 knowledge/tools/gen_turret_shots.py" + BT + ". The script reparses " + BT + "Blocks.java" + BT + " and checks that each definition contains " + BT + 'new <Class>("<id>")' + BT + " and each evidence line contains its required token; any failure exits with code 1 and prints " + BT + "[FAIL]" + BT + ".")
    A("")
    A("Note: this table does **not** rewrite " + BT + "turrets.json" + BT + ". Downstream consumers (" + BT + "knowledge/tools/gen_turrets.py" + BT + " and article methodology) must read both tables.")
    A("")
    A("## Regeneration commands")
    A("")
    A(BT * 3)
    A("python -u knowledge/tools/extract_rt.py            # regenerate the JAR-reflected tables and this README")
    A("python -u knowledge/tools/extract_rt.py --out DIR  # choose an output directory")
    A(BT * 3)
    A("")
    A("Generated: %s; elapsed: %.1fs" % (gen_time, elapsed))
    A("")
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L))

if __name__ == "__main__":
    main()
