# DCR Debug — Step 2: Object Lifecycle Verification

## Questions to Answer

1. Внутри `PropertyResolver._create_from_profile()`:
   - Создаётся ли объект Property?
   - Вызывается ли `session.add(property)`?

2. Что возвращает `PropertyResolver.resolve()`:
   - `Property(...)` или `None`?

3. Что возвращает `ClientResolver.resolve()`:
   - `ResolutionResult(...)` или `None`?

4. Где происходит первый `session.add()` для:
   - Property
   - Client
   - DealParticipant

## Logging Strategy

Добавить детальное логирование в:
1. `PropertyResolver._create_from_profile()`
2. `ClientResolver._create_from_profile()`
3. `PropertyResolver.resolve()`
4. `ClientResolver.resolve()`
5. `DealContextResolver.apply()`
6. `DealApplicationService.attach_property()`
7. `DealApplicationService.add_participant()`
