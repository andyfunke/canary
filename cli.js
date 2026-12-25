#!/usr/bin/env node
'use strict'
const fs=require('node:fs'),C=require('./canary.js')
const args=process.argv.slice(2)
const board=args[0]==='--snapshot'?JSON.parse(fs.readFileSync(args.splice(0,2)[1],'utf8')):C.four()
const result=C.run(board,'atlas.canary '+(args.join(' ')||'help'))
console.log(JSON.stringify(result,null,2))
if(['blocked','stale'].includes(result.disposition))process.exitCode=1
