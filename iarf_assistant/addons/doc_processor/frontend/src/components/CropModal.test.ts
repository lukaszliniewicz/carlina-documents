import { afterEach,beforeEach,expect,it,vi } from 'vitest';
import { mount,tick,unmount } from 'svelte';
import CropModal from './CropModal.svelte';
import { loadCropPages,loadCropPreview,saveCrop } from '../lib/api';

vi.mock('../lib/api',()=>({loadCropPages:vi.fn(),loadCropPreview:vi.fn(),saveCrop:vi.fn()}));
beforeEach(()=>{
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value:function(){this.open=true;}});
  Object.defineProperty(HTMLDialogElement.prototype,'close',{configurable:true,value:function(){this.open=false;}});
  vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(null);
  vi.stubGlobal('ResizeObserver',class { observe(){} unobserve(){} disconnect(){} });
  vi.mocked(loadCropPages).mockResolvedValue({success:true,total_pages:360,crop_settings:{},pages:Array.from({length:360},(_,i)=>({page_index:i,page_number:i+1,thumbnail_url:`/pages/${i}`,in_page_range:true}))});
  vi.mocked(loadCropPreview).mockResolvedValue({success:true} as never);
});
afterEach(()=>{document.body.replaceChildren();vi.restoreAllMocks();vi.unstubAllGlobals();});

it('keeps a long PDF bounded, jumps to its final page, and protects exclusions',async ()=>{
  const target=document.createElement('div');document.body.append(target);const closed=vi.fn();
  const component=mount(CropModal,{target,props:{open:true,documentId:'doc-1'},events:{close:closed}});
  await vi.waitFor(()=>expect(target.textContent).toContain('360/360 included'));
  expect(target.querySelectorAll('.dp-crop-page-card').length).toBeLessThan(15);
  expect(target.querySelector('.dp-crop-page-card .dp-crop-flags')?.textContent).toContain('Right');
  const jump=target.querySelector<HTMLInputElement>('[aria-label="Preview PDF page"]')!;
  jump.value='360';jump.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));await tick();
  expect(target.querySelector('.dp-crop-page-card.is-selected')?.textContent).toContain('Page 360');
  expect(target.querySelector('.dp-crop-page-card.is-selected .dp-crop-flags')?.textContent).toContain('Left');
  expect(target.querySelector<HTMLElement>('.dp-crop-page-list')!.scrollTop).toBe(359*224);
  const card=target.querySelector('.dp-crop-page-card.is-selected')!;
  [...card.querySelectorAll('button')].find(b=>b.textContent?.trim()==='Exclude')!.click();await tick();
  expect(target.textContent).toContain('359/360 included');
  target.querySelector<HTMLButtonElement>('[aria-label="Close"]')!.click();await tick();
  await vi.waitFor(()=>expect([...document.querySelectorAll('button')].some(b=>b.textContent?.trim()==='Keep editing')).toBe(true));
  [...document.querySelectorAll('button')].find(b=>b.textContent?.trim()==='Keep editing')!.click();await tick();
  expect(closed).not.toHaveBeenCalled();
  expect(target.textContent).toContain('359/360 included');
  await unmount(component);
});

it('keeps to the mode that was chosen last, and offers a suggestion only if there is one',async ()=>{
  const answers:((value:unknown)=>void)[]=[];
  vi.mocked(loadCropPreview).mockImplementation(()=>new Promise(resolve=>answers.push(resolve as never)));
  const target=document.createElement('div');document.body.append(target);
  const component=mount(CropModal,{target,props:{open:true,documentId:'doc-1'}});
  const press=(name:string)=>[...target.querySelectorAll('button')].find(b=>b.textContent?.trim()===name)!;
  await vi.waitFor(()=>expect(answers).toHaveLength(1));
  const mode=await vi.waitFor(()=>[...target.querySelectorAll('select')].find(item=>item.querySelector('option[value="single"]'))!);
  mode.value='single';mode.dispatchEvent(new Event('change',{bubbles:true}));await tick();
  answers[0]({success:true,previews:{left:{suggested_crop_box:[0.1,0.1,0.8,0.9],used_page_count:1}}});
  await vi.waitFor(()=>expect(answers).toHaveLength(2));
  expect(target.textContent).not.toContain('1 page');
  answers[1]({success:true,previews:{single:{used_page_count:1}}});
  await vi.waitFor(()=>expect(target.textContent).toContain('1 page'));
  expect(press('Back to the suggestion').disabled).toBe(true);
  await unmount(component);
});

it('starts with the margins that fit the text, in one size for both sides',async ()=>{
  const suggestion=(box:number[])=>({suggested_crop_box:box,used_page_count:1});
  vi.mocked(loadCropPreview).mockResolvedValue({success:true,previews:{left:suggestion([0.1,0.1,0.8,0.9]),right:suggestion([0.2,0.1,0.8,0.85])}} as never);
  vi.mocked(saveCrop).mockResolvedValue(undefined as never);
  const target=document.createElement('div');document.body.append(target);const saved=vi.fn();
  const component=mount(CropModal,{target,props:{open:true,documentId:'doc-1'},events:{saved}});
  const press=(name:string)=>[...target.querySelectorAll('button')].find(b=>b.textContent?.trim()===name)!;
  await vi.waitFor(()=>expect(press('Keep whole pages')).toBeTruthy());
  await vi.waitFor(()=>expect(target.textContent).toContain('1 page'));
  press('Crop and start').click();
  await vi.waitFor(()=>expect(saved).toHaveBeenCalledOnce());
  const sent=vi.mocked(saveCrop).mock.calls[0][1] as {crop_boxes:{left:number[];right:number[]}};
  const size=(box:number[])=>[box[2]-box[0],box[3]-box[1]].map(value=>Number(value.toFixed(3)));
  expect(size(sent.crop_boxes.left)).toEqual([0.7,0.8]);
  expect(size(sent.crop_boxes.right)).toEqual([0.7,0.8]);
  await unmount(component);
});

it('never saves the margins suggested for the other order of pages',async ()=>{
  const suggestion=(box:number[])=>({suggested_crop_box:box,used_page_count:1});
  const answers:((value:unknown)=>void)[]=[];
  vi.mocked(loadCropPreview).mockImplementation(()=>new Promise((resolve,reject)=>answers.push(((value:unknown)=>value instanceof Error?reject(value):resolve(value as never)))));
  vi.mocked(saveCrop).mockReset().mockResolvedValue(undefined as never);
  const target=document.createElement('div');document.body.append(target);
  const component=mount(CropModal,{target,props:{open:true,documentId:'doc-1'}});
  const press=(name:string)=>[...target.querySelectorAll('button')].find(b=>b.textContent?.trim()===name)!;
  await vi.waitFor(()=>expect(answers).toHaveLength(1));
  answers[0]({success:true,previews:{left:suggestion([0.1,0.1,0.8,0.9]),right:suggestion([0.2,0.1,0.9,0.9])}});
  await vi.waitFor(()=>expect(press('Crop and start').disabled).toBe(false));
  const side=[...target.querySelectorAll('select')].find(item=>item.querySelector('option[value="left"]'))!;
  side.value='left';side.dispatchEvent(new Event('change',{bubbles:true}));await tick();
  expect(press('Crop and start').disabled).toBe(true);
  await vi.waitFor(()=>expect(answers).toHaveLength(2));
  answers[1](new Error('No preview.'));
  await vi.waitFor(()=>expect(press('Crop and start').disabled).toBe(false));
  [...target.querySelectorAll('button')].find(b=>b.textContent?.trim()==='Exclude')!.click();await tick();
  await vi.waitFor(()=>expect(answers).toHaveLength(3));
  answers[2](new Error('No preview.'));
  await vi.waitFor(()=>expect(press('Crop and start').disabled).toBe(false));
  press('Crop and start').click();await tick();
  expect(target.querySelector('[role="alert"]')?.textContent).toContain('Draw a frame');
  expect(saveCrop).not.toHaveBeenCalled();
  await unmount(component);
});
