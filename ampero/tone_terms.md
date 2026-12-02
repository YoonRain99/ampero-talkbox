# 톤 표현 언어표

사용자가 한국어로 소리를 묘사할 때 노브로 옮기는 기준이다. 같은 말에는 같은 첫 수를 둔다. `tone_terms` 도구가 부를 때마다 이 파일을 새로 읽는다.

- 각 행은 그 말이 가리키는 지금 소리의 상태다. 불만으로 나오면 반대쪽으로, "더 ~하게"면 같은 쪽으로 움직인다.
- "먼저 건드릴 곳"은 Hotone 에디터의 노브 이름이다. 모델마다 이름이 다르면 모델 설명을 보고 같은 역할의 노브를 고른다.
- CAB의 Hi Cut은 IR 블록에서 High Cut이다. CAB Low Cut 기본값 19와 Hi Cut 기본값 20001은 꺼진 상태다.
- EQ의 Hz는 EQ 블록에서 가장 가까운 대역을 뜻한다. Graphic EQ(10밴드)와 Para EQ는 대역을 고를 수 있고, Guitar EQ 1·2는 대역이 고정이다.
- "확인 질문"이 있으면 노브를 움직이기 전에 묻는다.
- 한 차례에 노브 하나만 바꾸고 무엇을 바꿨는지 말한다. 사용자가 판정하기 전에는 다음 수로 넘어가지 않는다.
- 게인을 올리면 그만큼 출력(Volume·Master·Level)을 내려 음량을 맞춘다.
- "뜻 확인 필요" 행은 아무것도 움직이지 않는다. 사용자에게 뜻을 묻는다.
- 근거는 확인됨(사용자가 맞다고 한 행) / 가이드(용어집·커뮤니티 글) / 추정으로 나뉜다. 괄호 안 영어는 용어집의 짝이고, 그 영어를 한국어와 짝지은 것은 추정이다. 용어집에도 노브를 어떻게 돌리라는 말은 없다.
- 표에 없는 말은 뜻을 묻고, 확인되면 행 추가를 제안한다.

## 대역·밝기
| 표현 | 지금 상태 | 먼저 건드릴 곳 | 확인 질문 | 근거 |
|---|---|---|---|---|
| 먹먹하다, 답답하다, 갑갑하다 | 고역이나 상위 중역이 적다 (muffled). 게인이 많아 뭉쳤을 수도 있다 | 앰프 Treble·Presence, CAB Hi Cut. 안 되면 Gain | 고음이 막혔나요, 음이 뭉쳤나요 | 아카라이브·디시 글(원인이 서로 다름), Bartlett(muffled), 제작자 실사용(2026-11-17, 갑갑하다는 Hi Cut 7000·Low Cut 100에서 나옴, 11-20 확인) |
| 다크하다, 어둡다 | 고역이 적다 (dark). 미들이 많아 뭉친 소리와는 다르다 | 앰프 Treble | 없음 | 제작자 실사용(2026-12-02, 스트랫으로 Black Twin Treble 35→50에서 "밝기는 괜찮아" 확인). 어둡다는 같은 뜻으로 본 추정 |
| 텁텁하다 | 저중역이 많다 (muddy, boxy) | CAB Low Cut, EQ 250Hz·400Hz 부근 | 먹먹하다와 같은 뜻인가요 | Bartlett(muddy 200-350Hz, boxy 250-600Hz), 제작자 실사용(2026-11-16) |
| 벙벙하다, 붕붕거린다 | 저역이 많다 (boomy) | 앰프 Bass, EQ 125Hz 부근, CAB Low Cut | 없음 | 디시 글, Seymour Duncan, Bartlett(boomy 125Hz) |
| 쨍하다, 쨍쨍하다 | 고역이 많다 (bright) | 앰프 Treble·Presence | 좋다는 뜻인가요, 과하다는 뜻인가요 | 아카라이브 글 |
| 귀가 아프다, 찌른다 | 상위 중역·고역이 튄다 (icepick, harsh) | 앰프 Presence, CAB Hi Cut, EQ 3kHz 부근 | 쨍하다와 다른 뜻인가요 | Seymour Duncan, Guitar World, Bartlett(harsh 2-6kHz) |
| 지글거린다 | 고역 질감이 거칠다 (fizz). 고역의 양과는 별개다 | CAB Hi Cut, 그다음 Gain | 좋다는 뜻인가요 | Seymour Duncan |
| 걸린다 | 드라이브를 걸었을 때 미들이 빠지고 쏴 하는 고역이 남는다. 지글거린다와 가깝다(추정) | CAB Hi Cut을 조금씩 내림, 그다음 앰프 Middle(추정). 한 번에 7000까지 내리면 과했다 | 드라이브를 켰을 때만 그런가요 | 제작자 실사용(2026-11-17, 11-20 확인) |
| 얇다, 가볍다 | 저역·저중역이 적다 (thin) | 앰프 Bass·Middle, CAB Low Cut | 없음 | Bartlett(thin, full 100-300Hz) |
| 두껍다, 빵빵하다 | 저역·저중역이 많고 또렷하다 (fat) | 앰프 Bass·Middle | 없음 | Seymour Duncan |
| 콧소리 난다 | 중역 한 곳이 튀어나왔다 (honky, nasal) | EQ 500Hz·1kHz 부근 | 텔레캐스터 특유의 트왱 쪽인가요 | Bartlett(honky 500-700Hz), Seymour Duncan(Twang) |
| 미들이 빠졌다, 돈샤리 | 중역이 적다 (scoop) | 앰프 Middle | 없음 | 미드 스쿱 설명(Riffhard), 돈샤리는 추정 |
| 따뜻하다 | 저역·저중역이 많고 고역이 부드럽다 (warm) | 앰프 Treble, Bass | 없음 | Seymour Duncan, Bartlett |
| 부드럽다, 크리미하다 | 고역이 거칠지 않고 중역이 이어진다 (creamy, smooth) | 앰프 Treble·Presence, Middle | 없음 | Seymour Duncan |
| 청량하다 | 고역이 막히지 않고 트였다. CAB Low Cut·Hi Cut을 둘 다 끈 상태(19·20001)에서 나온 말이다 | CAB Hi Cut·Low Cut | 시원하다와 같은 뜻인가요 | 제작자 실사용(2026-11-17, 11-20 확인) |
| 시원하다, 시원시원하다 | 뜻 확인 필요. 가설은 고역이 트이고 저중역이 정리된 상태 | 뜻을 정하기 전엔 안 움직임 | 밝다는 뜻인가요, 넓다는 뜻인가요 | 제작자 실사용(2026-11-16, 가설) |

## 게인·질감
| 표현 | 지금 상태 | 먼저 건드릴 곳 | 확인 질문 | 근거 |
|---|---|---|---|---|
| 찌그러져야, 더 깨지게 | 게인이 적다 | 앰프·드라이브 Gain. 올린 만큼 Volume·Master로 음량을 맞춤 | 없음 | 제작자 실사용(2026-11-16) |
| 뭉개진다, 뭉친다 | 게인이나 저중역이 많아 음이 안 나뉜다 (mushy) | Gain, 그다음 드라이브 Tone·Tight | 코드에서인가요, 단음에서인가요 | 디시 글, Seymour Duncan |
| 퍼진다, 루즈하다 | 저역이 많고 어택이 흐리다 (floppy) | 드라이브 Tight, 앰프 Bass | 없음 | Seymour Duncan, 노브는 추정 |
| 힘없다, 바디감 없다 | 게인이 너무 적거나 저중역이 적다 | Gain, Middle. Bass는 올리지 않음 | 없음 | 디시 글 |
| 눌렸다, 다이내믹이 없다 | 압축이 많다 (compressed, squashed) | 컴프 Sustain, 그다음 Gain | 없음 | Seymour Duncan, Bartlett |
| 찰지다, 쫀득하다 | 뜻 확인 필요 | 안 움직임 | 어떤 소리를 떠올리시나요 | 출처 없음 |

## 합주·음량
| 표현 | 지금 상태 | 먼저 건드릴 곳 | 확인 질문 | 근거 |
|---|---|---|---|---|
| 묻힌다, 안 뚫고 나온다 | 게인이 많거나 중역이 모자라다 | Gain, 그다음 앰프 Middle | 혼자 칠 때인가요, 합주 때인가요 | 디시 글(게인), 중역은 추정 |
| 튀다, 튀어나온다 | 음량이 크거나 상위 중역이 많다 (forward) | 패치 볼륨, 그다음 Presence | 음량인가요, 음색인가요 | Bartlett(forward 2-5kHz) |
| 터지다, 피크가 뜬다 | 출력이 크다 | 게인을 올린 블록의 Volume·Level부터. Micro Boost는 Gain이 곧 출력 | 피크가 어디서 보이나요 | 제작자 실사용(2026-11-16), 에디터 설명 |

## 공간
| 표현 | 지금 상태 | 먼저 건드릴 곳 | 확인 질문 | 근거 |
|---|---|---|---|---|
| 공간감이 없다, 건조하다 | 리버브·딜레이가 적다 (dry) | 리버브 Mix·Decay, 딜레이 Mix | 리버브 쪽인가요, 딜레이 쪽인가요 | Bartlett(dry, spacious), 제작자 실사용(2026-11-16, 판정 못 받음) |
| 울린다, 멀게 들린다 | 리버브가 많다 (distant) | 리버브 Mix, 그다음 Pre Delay(추정) | 없음 | Bartlett(distant) |

## 출처
- Bruce Bartlett, Sound-Quality Glossary (2010): https://cdn.shopify.com/s/files/1/0247/3799/files/sound_quality_glossary.pdf
- Seymour Duncan, Dictionary of Tone Terms: https://www.seymourduncan.com/?p=15559
- Guitar World, A guitarist's guide to EQ: https://guitarworld.com/features/a-guitarists-guide-to-eq-how-to-make-your-guitar-tone-bigger-and-better-than-ever-before
- Riffhard, How to Scoop Mids on a Guitar: https://www.riffhard.com/?p=36829
- 디시인사이드 일렉트릭기타 마이너 갤러리, 게인 설명 글: https://gall.dcinside.com/mgallery/board/view/?id=electricguitar&no=1204201
- 아카라이브 기타 채널, 멀티이펙터 톤 가이드: https://arca.live/b/guitar/134595420
- 에디터 설명: 사용자 PC에 설치된 Hotone Ampero II 에디터의 모델 설명
