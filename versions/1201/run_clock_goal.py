"""Use the clock task with the unchanged all-frame runner."""
import asyncio
import run_qwen_async

run_qwen_async.run_house.goals['paint']='흰 작업 영역 안에 검은 선으로 10시 10분을 가리키는 아날로그 시계를 그려줘. 둥근 테두리와 가운데에서 뻗는 짧은 시침, 긴 분침, 12·3·6·9시 방향의 눈금을 그려줘.'
if __name__=='__main__':
    asyncio.run(run_qwen_async.main())
