// Only the first snapshot may preselect a recommendation. Never switch a user's device silently.
export function chooseDevice(plan,previous,clicked){
  const version=plan.policy.version;
  let id=clicked??(previous?previous.id:plan.recommended);
  const suggested=clicked===undefined&&(previous?.suggested??true);
  if((previous&&previous.version!==version)||(suggested&&id!==plan.recommended)||
      !plan.devices.some(item=>item.id===id&&item.selectable))id=null;
  return {id,version,suggested};
}
