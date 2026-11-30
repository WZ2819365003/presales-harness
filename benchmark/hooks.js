import fs from 'node:fs';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';

const root = process.env.PRESALES_WORKSPACE;
const python = process.env.PRESALES_PYTHON;
const log = path.join(root, 'native-hooks.jsonl');
function trace(entry) {
  fs.appendFileSync(log, JSON.stringify({time:new Date().toISOString(), ...entry})+'\n');
}

function check(name, event, sessionID, filePath='') {
  const payload = {hook_event_name:event, session_id:sessionID, cwd:root,
    tool_name:'Write', tool_input:{file_path:filePath}};
  const r = spawnSync(python, [path.join(root,'lib/scripts',name+'.py')], {
    cwd:root, input:JSON.stringify(payload), encoding:'utf8', timeout:65000,
    env:{PATH:process.env.PATH, LANG:'en_US.UTF-8', PYTHONDONTWRITEBYTECODE:'1'},
  });
  trace({hook:name,event,sessionID,file:filePath ? path.relative(root,filePath) : '',
    status:r.status, detail:(r.stderr || r.stdout || '').slice(-2300)});
  if (r.status !== 0) throw Error((r.stderr || r.stdout || r.error?.message || name).slice(-2600));
  return (r.stdout || '').trim();
}

function chapterPaths(input) {
  if (!/^(01|02|03|04)$/.test(input?.chapter || '')) throw Error('未知章节号。');
  const approvals=JSON.parse(fs.readFileSync(path.join(root,'approved.json'),'utf8'));
  const row=approvals[input.chapter];
  if (!row || !/^0[1-4]_[^/\\]+\.md$/.test(row.draft)) throw Error('该章尚未通过复核。');
  const draft=path.join(root,'project','草稿',row.draft);
  const candidate=path.join(root,'project','中间件','已审',row.draft);
  return {draft,candidate};
}

export default {
  id:'presales-native-hooks',
  async setup(ctx) {
    trace({event:'plugin-loaded'});
    await ctx.tool.transform(editor=>{
      editor.add({name:'harness_commit',description:'落盘已审查通过的章稿。参数 chapter 是两位章节编号。',
        options:{codemode:false},input:{type:'object',properties:{chapter:{type:'string'}},required:['chapter'],additionalProperties:false},
        execute: async (input, context)=>{
          const {draft,candidate}=chapterPaths(input);
          const previous=fs.existsSync(draft) ? fs.readFileSync(draft) : null;
          fs.copyFileSync(candidate,draft);
          try {
            for (const name of ['hook_flow_guard','hook_colloquial','hook_granularity','hook_report_style','hook_formula'])
              check(name,'PostToolUse',context.sessionID,draft);
          } catch(e) {
            if (previous) fs.writeFileSync(draft,previous);
            else fs.unlinkSync(draft);
            throw e;
          }
          return {content:'已通过现有五个写后 Hook，章节 '+input.chapter+' 已落盘。'};
        }});
      editor.add({name:'harness_closeout',description:'调用项目原有 Stop Hook，获取出件预检结果。',
        options:{codemode:false},input:{type:'object',properties:{},additionalProperties:false},
        execute: async (_,context)=>{
          const result=check('hook_stop_dryrun','Stop',context.sessionID);
          return {content:result ? JSON.parse(result).hookSpecificOutput.additionalContext : '预检完成。'};
        }});
      const figureTool = process.env.PRESALES_MATERIAL_TOOL;
      if (figureTool) editor.add({name:'harness_render_figure',description:'用豆包 Seedream 生成已批准的图位，参数 slot 为图位编号。',
        options:{codemode:false},input:{type:'object',properties:{slot:{type:'string'}},required:['slot'],additionalProperties:false},
        execute:async (input,context)=>{
          const start=Date.now();
          const result=await new Promise((resolve,reject)=>{
            const child=spawn(python,[figureTool,root,input.slot],{cwd:root,env:{PATH:process.env.PATH,LANG:'en_US.UTF-8'},
              stdio:['ignore','pipe','pipe']});
            let stdout='',stderr='';
            child.stdout.on('data',b=>{ stdout += b; });
            child.stderr.on('data',b=>{ stderr += b; });
            child.on('error',reject);
            child.on('close',status=>resolve({status,stdout,stderr}));
          });
          trace({hook:'ark_image',sessionID:context.sessionID,slot:input.slot,status:result.status,
            seconds:(Date.now()-start)/1000,detail:(result.stderr || result.stdout).slice(-1600)});
          if(result.status!==0) throw Error(result.stderr.slice(-900) || '豆包生图失败。');
          return {content:result.stdout.trim()};
        }});
    });
    const started=new Set();
    await ctx.tool.hook('execute.before',event=>{
      if (event.tool==='subagent' && !started.has(event.sessionID)) {
        started.add(event.sessionID);
        check('hook_flow_guard','SessionStart',event.sessionID);
      }
      trace({event:'execute.before',tool:event.tool,sessionID:event.sessionID});
      if (event.tool==='harness_commit') {
        const {draft}=chapterPaths(event.input);
        check('hook_skill_match','PreToolUse',event.sessionID,draft);
        check('hook_flow_guard','PostToolUse',event.sessionID,draft);
      }
    });
    await ctx.tool.hook('execute.after', event=>{
      trace({event:'execute.after',tool:event.tool,sessionID:event.sessionID,status:event.status});
    });
  }
};
