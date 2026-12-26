from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import and_, func
from models import (
    Company,
    User,
    TableMaster,
    ItemCategory,
    Item,
    TablePurchase,
    TableTextPurchase,
    Reservation,
    ReservationPurchase,
    TableHistory,
    TableHistoryPurchase,
    TableTextPurchaseHistory,
    TablePurchaseLog,
    Notification,
    BidList,
    LogHistory,
    SetMenu,
    SetMenuItem,
    BidHistory,
    ChatRoom,
    ChatRoomMember,
    ChatMessage,
    utc_now,
)
from schemas import (
    CompanyCreate,
    CompanyUpdate,
    CompanyInstaUpdate,
    UserCreate,
    UserUpdate,
    TableCreate,
    TableUpdate,
    ItemCategoryCreate,
    ItemCategoryUpdate,
    ItemCreate,
    ItemUpdate,
    TablePurchaseUpdate,
    ReservationUpdate,
    ReservationPurchaseCreate,
    ReservationPurchaseUpdate,
    TablePurchaseLogCreate,
    ReservationCreate,
    BidListCreate,
    BidListUpdate,
    LogHistoryCreate,
    SetMenuCreate,
    SetMenuUpdate,
    SetMenuItemCreate,
    JoinCompanyWithCode,
    ChangeSection,
    PurchaseBatchCreate,
    TableTextPurchaseCreate,
    TableTextPurchaseUpdate,
)
from typing import Optional
from datetime import datetime, UTC, date, time, timedelta
from zoneinfo import ZoneInfo
import random
import re
import uuid

KST = ZoneInfo("Asia/Seoul")
BUSINESS_DAY_START = time(18, 0)


def get_business_date(dt: Optional[datetime] = None) -> date:
    target = dt or datetime.now(UTC)
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)

    local_dt = target.astimezone(KST)
    local_time = local_dt.time()
    if local_time >= BUSINESS_DAY_START:
        return local_dt.date()
    return local_dt.date() - timedelta(days=1)


def recalculate_table_total_price(db: Session, table_id: str):
    db_table = get_table(db, table_id)

    if db_table is None:
        return None

    logs = get_purchase_logs(db, table_id)
    text_purchases = get_text_purchases_by_table(db, table_id)

    db_table.total_price = (db_table.base_price or 0) + sum(
        log.total_price for log in logs
    ) + sum(purchase.price for purchase in text_purchases)

    return db_table


def recalculate_res_table_total_price(db: Session, table_id: str):
    db_table = get_table(db, table_id)

    if db_table is None:
        return None

    purchases = get_res_purchases_by_table(db, table_id)

    db_table.total_price = sum(purchase.total_price for purchase in purchases)

    return db_table


# ========================
# COMPANY
# ========================
def get_company_region(address: str) -> str:
    if "이태원" in address:
        return "이태원"
    if "와우산" in address:
        return "홍대"

    road = re.search(
        r"(?:^|\s)(강남대로|테헤란로|봉은사로|역삼로|도산대로|압구정로|논현로|언주로|선릉로)"
        r"(?:(\d+)길)?\s+(\d+)(?=-|\s|$)",
        address,
    )
    if re.search(r"(?:^|\s)가로수길(?:\s|$)", address):
        return "신사/압구정"
    if road is None:
        return "기타"

    road_name, lane_number, building_number = road.groups()
    number = int(lane_number if lane_number is not None else building_number)
    if lane_number is None:
        if road_name == "강남대로" and 350 <= number <= 500:
            return "강남"
        if (
            road_name == "강남대로"
            and 620 <= number <= 690
            or road_name == "압구정로"
            and 150 <= number <= 500
        ):
            return "신사/압구정"
        return "기타"

    gangnam_ranges = {
        "강남대로": (61, 118),
        "테헤란로": (1, 15),
        "봉은사로": (2, 20),
        "역삼로": (1, 17),
    }
    sinsa_apgujeong_ranges = {
        "강남대로": ((150, 164),),
        "도산대로": ((1, 61),),
        "압구정로": ((1, 60),),
        "논현로": ((149, 165), (167, 177)),
        "언주로": ((164, 174),),
        "선릉로": ((153, 161),),
    }
    if road_name in gangnam_ranges:
        lower, upper = gangnam_ranges[road_name]
        if lower <= number <= upper:
            return "강남"
    for lower, upper in sinsa_apgujeong_ranges.get(road_name, ()):
        if lower <= number <= upper:
            return "신사/압구정"
    return "기타"


def create_company(db: Session, company: CompanyCreate, user: User):
    invite_code = generate_invitation_code(db)
    default_categories = [
        "데킬라",
        "리큐르",
        "믹서",
        "믹서(무료)",
        "보드카",
        "브랜디",
        "샴페인",
        "와인",
        "위스키",
        "진",
        "럼",
    ]
    db_company = Company(
        id=str(uuid.uuid4()),
        name=company.name,
        region=get_company_region(company.address),
        address=company.address,
        invite_code=invite_code,
        bid_end_at=time(22, 0),
    )

    db.add(db_company)
    db.flush()
    create_tables_for_company(db, db_company.id)
    user.role = "owner"
    user.company_id = db_company.id
    remove_user_chat_memberships(db, user.id)
    add_user_to_default_chat_room(db, db_company.id, user.id)

    for category in default_categories:
        db_category = ItemCategory(
            category_name=category,
            sort_order=0,
            is_active=True,
            is_mixer=category == "믹서(무료)",
            company_id=db_company.id,
        )

        db.add(db_category)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(db_company)  # 여기서 created_at 등 자동 정보 생성
    return db_company


def get_company(db: Session, company_id: str):
    return db.query(Company).filter(Company.id == company_id).first()


def get_companies(db: Session):  # 전체 회사 반환
    return db.query(Company).all()


def update_company_insta(
    db: Session, company_id: str, insta_update: CompanyInstaUpdate
):
    db_company = get_company(db, company_id)
    if db_company is None:
        return None
    if insta_update.insta is not None:
        db_company.insta = insta_update.insta

    db.commit()
    db.refresh(db_company)
    return db_company


def update_company(db: Session, company_id: str, company_update: CompanyUpdate):
    # sections 검사~저장 사이에 다른 요청이 끼어들지 않도록 행 잠금
    db_company = (
        db.query(Company).filter(Company.id == company_id).with_for_update().first()
    )
    if db_company is None:
        return None
    current_sections = list(db_company.sections or [])
    if company_update.sort_sections_alphabetically:
        db_company.sections = sorted(
            current_sections, key=lambda section: (section.casefold(), section)
        )
    elif company_update.sections is not None:
        # 순서 변경만 허용: 현재 섹션과 구성(개수/중복 포함)이 같아야 한다.
        if sorted(company_update.sections) != sorted(current_sections):
            return "Sections Changed"
        db_company.sections = list(company_update.sections)
    if company_update.bid_end_at is not None:
        db_company.bid_end_at = company_update.bid_end_at
    if company_update.bid_days is not None:
        db_company.bid_days = sorted(set(company_update.bid_days))
    if company_update.auto_allow is not None:
        db_company.auto_allow = company_update.auto_allow
    if company_update.auto_shift is not None:
        db_company.auto_shift = company_update.auto_shift

    db.commit()
    db.refresh(db_company)
    return db_company


def modify_section(db: Session, company_id: str, section_change: ChangeSection):
    db_company = get_company(db, company_id)
    if db_company is None:
        return "Company not Exists"
    if section_change.old_name not in db_company.sections:
        return "Section not Exists"
    if section_change.new_name in db_company.sections:
        return "Section Already Exists"
    db_company.sections = [
        section_change.new_name if section == section_change.old_name else section
        for section in db_company.sections
    ]

    db_tables = db.query(TableMaster).filter(
        TableMaster.company_id == company_id,
        TableMaster.section == section_change.old_name,
    )
    index = 1
    for table in db_tables:
        table.section = section_change.new_name
        table.tablename = f"{section_change.new_name}-{index}"
        index += 1

    db.commit()
    db.refresh(db_company)
    return db_company


def add_section(db: Session, company_id: str, added_section: str):
    db_company = get_company(db, company_id)
    if db_company is None:
        return "Company not Exists"
    if added_section in db_company.sections:
        return "Section Already Exists"
    db_company.sections = [*db_company.sections, added_section]
    index = 1
    for i in range(10):
        db_table = TableMaster(
            id=str(uuid.uuid4()),
            tablename=f"{added_section}-{index}",
            section=added_section,
            status="available",
            customer=None,
            phonenumber=None,
            persons=0,
            remark="",
            total_price=0,
            company_id=db_company.id,
        )
        db.add(db_table)
        index += 1
    db.commit()
    db.refresh(db_company)
    return db_company


def delete_section(db: Session, company_id: str, removed_section: str):
    db_company = get_company(db, company_id)
    if db_company is None:
        return "Company not Exists"
    if removed_section not in db_company.sections:
        return "Section not Exists"

    db_tables = (
        db.query(TableMaster)
        .filter(
            TableMaster.company_id == company_id,
            TableMaster.section == removed_section,
        )
        .all()
    )
    for table in db_tables:
        db.query(BidList).filter(BidList.table_id == table.id).delete(
            synchronize_session=False
        )
        db.query(TablePurchaseLog).filter(TablePurchaseLog.table_id == table.id).delete(
            synchronize_session=False
        )
        db.delete(table)

    db_company.sections = [
        section for section in db_company.sections if section != removed_section
    ]
    db.commit()
    db.refresh(db_company)
    return db_company


def get_company_by_invite_code(db: Session, invite_code: str):
    return db.query(Company).filter(Company.invite_code == invite_code).first()


def generate_invitation_code(db: Session):
    invite_code_chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    for _ in range(20):
        code = "".join(random.choice(invite_code_chars) for _ in range(6))

        existing_company = get_company_by_invite_code(db, code)
        if existing_company is None:
            return code

    raise Exception("Failed to generate invitation code")


def regenerate_invite_code(db: Session, company_id: str):
    db_company = get_company(db, company_id)
    if db_company is None:
        return None

    db_company.invite_code = generate_invitation_code(db)
    db.commit()
    db.refresh(db_company)
    return db_company


def join_company_with_code(db: Session, request: JoinCompanyWithCode, user: User):
    db_company = get_company_by_invite_code(db, request.code)
    if db_company is None:
        return None

    user.company_id = db_company.id
    user.role = "user"
    remove_user_chat_memberships(db, user.id, keep_company_id=db_company.id)
    add_user_to_default_chat_room(db, db_company.id, user.id)

    db.commit()
    db.refresh(user)
    return user


# ========================
# USER
# ========================
def create_user(db: Session, user: UserCreate):
    db_user = User(
        id=user.id,
        username=user.username,
        email=user.email,
        fcmtoken=user.fcmtoken,
        tablecardfields=user.tablecardfields,
        signup_from=user.signup_from,
    )

    db.add(db_user)
    db.commit()
    db.refresh(db_user)

    return db_user


class UserEmailConflictError(Exception):
    pass


def ensure_user_profile(
    db: Session,
    user_id: str,
    username: str,
    email: str,
    tablecardfields: list[str],
    fcmtoken: str | None,
    signup_from: str | None,
):
    db_user = get_user(db, user_id)
    if db_user is not None:
        return db_user

    if db.query(User).filter(User.email == email).first() is not None:
        raise UserEmailConflictError

    db_user = User(
        id=user_id,
        username=username,
        email=email,
        fcmtoken=fcmtoken,
        tablecardfields=tablecardfields,
        signup_from=signup_from,
    )
    db.add(db_user)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()

        existing_user = get_user(db, user_id)
        if existing_user is not None:
            return existing_user

        if db.query(User).filter(User.email == email).first() is not None:
            raise UserEmailConflictError from exc
        raise
    except Exception:
        db.rollback()
        raise

    db.refresh(db_user)
    return db_user


def get_user(db: Session, user_id: str):
    return db.query(User).filter(User.id == user_id).first()


def get_users_by_company(db: Session, company_id: str):
    return db.query(User).filter(User.company_id == company_id).all()


def update_user(db: Session, user_id: str, user_update: UserUpdate):
    # 만약 수정 사항이 있으면 main.py의 주석 달린 줄로 인해서 이미 UserUpdate형태로 데이터가 들어온다.
    # main.py에서 user_update: UserUpdate로 선언했기 때문에
    # 여기에는 이미 검증이 끝난 UserUpdate 객체가 들어온다.
    db_user = get_user(db, user_id)

    update_data = user_update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_user, key, value)
    db_user.last_login_at = utc_now()

    db.commit()
    db.refresh(db_user)

    return db_user


## def verify_phone


def delete_user(db: Session, user_id: str):
    db_user = get_user(db, user_id)
    if db_user is None:
        return False
    db.delete(db_user)
    db.commit()
    return True


# ========================
# TABLE
# ========================
def create_table(db: Session, table: TableCreate):
    db_table = TableMaster(
        id=str(uuid.uuid4()),
        tablename=table.tablename,
        section=table.section,
        status=table.status,
        customer=table.customer,
        phonenumber=table.phonenumber,
        persons=table.persons,
        remark=table.remark,
        total_price=table.total_price,
        base_price=table.base_price,
        company_id=table.company_id,
        user_id=table.user_id,
        user_name=table.user_name,
        from_bid=False,
    )

    db.add(db_table)
    db.commit()
    db.refresh(db_table)

    return db_table


def get_table(db: Session, table_id: str):
    return db.query(TableMaster).filter(TableMaster.id == table_id).first()


def get_tables_by_company(db: Session, company_id: str):
    return db.query(TableMaster).filter(TableMaster.company_id == company_id).all()


def get_tables_by_company_and_section(
    db: Session,
    company_id: str,
    section: str,
):
    return (
        db.query(TableMaster)
        .filter(
            TableMaster.company_id == company_id,
            TableMaster.section == section,
        )
        .all()
    )


def update_table(db: Session, table_update: TableUpdate, table_id: str):
    db_table = get_table(db, table_id)

    update_data = table_update.model_dump(exclude_unset=True)

    for key, value in update_data.items():
        setattr(db_table, key, value)

    db.commit()
    db.refresh(db_table)

    return db_table


def delete_table(
    db: Session,
    table_id: str,
):
    db_table = get_table(db, table_id)
    if db_table is None:
        return False

    db.delete(db_table)
    db.commit()
    return True


def create_tables_for_company(
    db: Session,
    company_id: str,
):
    db_company = get_company(db, company_id)
    default_tables = []
    sections = db_company.sections
    for section in sections:
        for number in range(10):
            default_tables.append(
                TableMaster(
                    id=str(uuid.uuid4()),
                    tablename=f"{section}-{number+1}",
                    section=section,
                    status="available",
                    customer=None,
                    phonenumber=None,
                    persons=0,
                    remark=None,
                    total_price=0,
                    base_price=0,
                    company_id=company_id,
                    user_id=None,
                    user_name=None,
                    from_bid=False,
                )
            )
    db.add_all(default_tables)
    return default_tables


def get_expired_timer_tables(db: Session):
    now = datetime.now(UTC)

    return (
        db.query(TableMaster)
        .filter(
            TableMaster.timer_end_at.isnot(None),
            TableMaster.timer_end_at <= now,
            TableMaster.timer_alert_sent_at.is_(None),
            TableMaster.status == "inuse",
        )
        .all()
    )


# ========================
# BIDLIST
# ========================
def create_bid_list(db: Session, bid: BidListCreate):
    db_bid = BidList(
        company_id=bid.company_id,
        company_name=bid.company_name,
        table_id=bid.table_id,
        user_id=bid.user_id,
        user_name=bid.user_name,
        user_phonenumber=bid.user_phonenumber,
        bid_price=bid.bid_price,
    )

    db.add(db_bid)
    db.commit()
    db.refresh(db_bid)
    return db_bid


def get_bid_list(db: Session, bid_id: int):
    return db.query(BidList).filter(BidList.id == bid_id).first()


def get_bid_list_by_table(db: Session, table_id: str):
    return db.query(BidList).filter(BidList.table_id == table_id).all()


def update_bid_list(db: Session, update_bid: BidListUpdate, bid_id: int):
    db_bid = get_bid_list(db, bid_id)
    if db_bid is None:
        return None
    update_data = update_bid.model_dump(exclude_unset=True)

    for key, value in update_data.items():
        setattr(db_bid, key, value)
    db.commit()
    db.refresh(db_bid)
    return db_bid


def delete_bid_list(db: Session, bid_id: int):
    db_bid = get_bid_list(db, bid_id)
    if db_bid is None:
        return None
    db.delete(db_bid)
    return True


# ========================
# ITEMCATEGORY
# ========================
def create_item_category(db: Session, category: ItemCategoryCreate, user: User):
    db_category = ItemCategory(
        category_name=category.category_name,
        sort_order=category.sort_order,
        is_active=category.is_active,
        is_mixer=category.is_mixer,
        company_id=user.company_id,
    )

    db.add(db_category)
    db.commit()
    db.refresh(db_category)

    return db_category


def get_item_category(db: Session, category_id: int):
    return db.query(ItemCategory).filter(ItemCategory.id == category_id).first()


def get_item_categories_by_company(db: Session, company_id: str):
    return db.query(ItemCategory).filter(ItemCategory.company_id == company_id).all()


def update_item_category(
    db: Session, category_update: ItemCategoryUpdate, category_id: int, company_id: str
):
    db_category = (
        db.query(ItemCategory)
        .filter(ItemCategory.company_id == company_id, ItemCategory.id == category_id)
        .first()
    )

    if db_category is None:
        return None
    if category_update.category_name is not None:
        db_category.category_name = category_update.category_name

    if category_update.sort_order is not None:
        db_category.sort_order = category_update.sort_order

    if category_update.is_active is not None:
        db_category.is_active = category_update.is_active

    if category_update.is_mixer is not None:
        db_category.is_mixer = category_update.is_mixer

    db.commit()
    db.refresh(db_category)
    return db_category


# ========================
# ITEM
# ========================
def create_item(db: Session, item: ItemCreate, company_id: str):
    category = (
        db.query(ItemCategory)
        .filter(
            ItemCategory.id == item.category_id,
            ItemCategory.company_id == company_id,
            ItemCategory.is_active.is_(True),
        )
        .first()
    )

    if category is None:
        return "Category not found"

    db_item = Item(
        item_name=item.item_name,
        item_price=item.item_price,
        is_active=item.is_active,
        company_id=company_id,
        category_id=category.id,
        has_mixer=item.has_mixer,
    )

    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item


def get_item(
    item_id: int,
    db: Session,
):
    return db.query(Item).filter(Item.id == item_id).first()


def get_items_by_company(
    company_id: str,
    db: Session,
):
    return db.query(Item).filter(Item.company_id == company_id).all()


def get_items_by_category(
    db: Session, category_id: int, company_region: Optional[str] = None
):
    query = db.query(Item).filter(Item.category_id == category_id)
    if company_region is not None:
        query = query.join(Company).filter(Company.region == company_region)
    return query.all()


## Item에는 region이 없고 Company에 있음. 그래서 join이 필요
## 조인 할 수도 있고, 안 할 수 있을 때


def get_items_by_company_and_category(
    company_id: str,
    category_id: int,
    db: Session,
):
    return (
        db.query(Item)
        .filter(
            Item.company_id == company_id,
            Item.category_id == category_id,
        )
        .all()
    )


def update_item(
    item_id: int,
    item_update: ItemUpdate,
    db: Session,
):
    db_item = get_item(item_id, db)

    if db_item is None:
        return None
    if item_update.item_name is not None:
        db_item.item_name = item_update.item_name
    if item_update.item_price is not None:
        db_item.item_price = item_update.item_price
    if item_update.is_active is not None:
        db_item.is_active = item_update.is_active
    if item_update.has_mixer is not None:
        db_item.has_mixer = item_update.has_mixer

    db.commit()
    db.refresh(db_item)
    return db_item


def delete_item(
    db: Session,
    item_id: int,
):
    db_item = get_item(item_id, db)
    if db_item is None:
        return None
    db.delete(db_item)
    db.commit()
    return True


# ========================
# TablePurchase 여기서부터는 db: Session 맨 앞에.
# ========================
# def create_purchase(
#     db: Session,
#     purchase: TablePurchaseCreate
# ):
#     db_item = get_item(purchase.item_id, db) # 이번에 주문한 아이템.
#     db_table = get_table(db, purchase.table_id)

#     existing_purchase = (
#         db.query(TablePurchase).filter( # 주문한 거 또 주문하는지 확인.
#             TablePurchase.table_id == purchase.table_id,
#             TablePurchase.item_id == purchase.item_id).first()
#         )

#     if existing_purchase is not None:
#         existing_purchase.quantity += purchase.quantity
#         # 바뀐 품목당 가격 재계산
#         existing_purchase.total_price = existing_purchase.quantity * existing_purchase.unit_price
#         recalculate_table_total_price(db, existing_purchase.table_id)
#         db_table.purchase_summary = build_purchase_summary(db, db_table.id)
#         db.commit()
#         db.refresh(existing_purchase)
#         return existing_purchase

#     unit_price = db_item.item_price
#     total_price = unit_price * purchase.quantity
#     item_name = db_item.item_name

#     db_purchase = TablePurchase(
#         table_id = purchase.table_id,
#         item_id = purchase.item_id,
#         quantity = purchase.quantity,
#         unit_price = unit_price,
#         total_price = total_price,
#         item_name = item_name
#     )

#     db.add(db_purchase)
#     db.flush()
#     recalculate_table_total_price(db, purchase.table_id)
#     if db_table.purchase_summary is True:
#         new_purchases = build_purchase_summary(db, db_table.id)
#         db_table.purchase_summary.append(p for p in new_purchases)
#     db_table.purchase_summary = build_purchase_summary(db, db_table.id)
#     db.commit()
#     db.refresh(db_purchase)
#     db.refresh(db_table)
#     return db_purchase


def get_purchase(
    db: Session,
    purchase_id: int,
):
    return db.query(TablePurchase).filter(TablePurchase.id == purchase_id).first()


def get_purchases_by_table(
    db: Session,
    table_id: str,
):
    return db.query(TablePurchase).filter(TablePurchase.table_id == table_id).all()


def update_purchase(
    db: Session, purchase_id: int, purchase_update: TablePurchaseUpdate
):
    db_purchase = get_purchase(db, purchase_id)
    if db_purchase is None:
        return None
    if purchase_update.item_name is not None:
        db_purchase.item_name = purchase_update.item_name
    if purchase_update.quantity is not None:
        db_purchase.quantity = purchase_update.quantity
    if purchase_update.table_id is not None:
        db_purchase.table_id = purchase_update.table_id
    if purchase_update.unit_price is not None:
        db_purchase.unit_price = purchase_update.unit_price
    # 품목별 총 가격 다시 계산
    db_purchase.total_price = db_purchase.unit_price * db_purchase.quantity

    recalculate_table_total_price(db, db_purchase.table_id)

    db.commit()
    db.refresh(db_purchase)
    return db_purchase


def delete_purchase(
    db: Session,
    purchase_id: int,
):
    db_purchase = get_purchase(db, purchase_id)
    if db_purchase is None:
        return False
    db.delete(db_purchase)
    db.commit()
    return True


def build_purchase_summary(db: Session, table_id: str) -> list[str]:
    purchases = (
        db.query(TablePurchaseLog)
        .filter(TablePurchaseLog.table_id == table_id)
        .order_by(TablePurchaseLog.batch_id)
        .all()
    )

    purchase_dict = {}

    for purchase in purchases:
        item_str = f"{purchase.item_name} {purchase.quantity}"

        if purchase.batch_id not in purchase_dict:
            purchase_dict[purchase.batch_id] = []

        purchase_dict[purchase.batch_id].append(item_str)

    summary = [", ".join(items) for items in purchase_dict.values()]
    summary.extend(
        purchase.description for purchase in get_text_purchases_by_table(db, table_id)
    )
    return summary


def get_text_purchase(db: Session, purchase_id: int):
    return (
        db.query(TableTextPurchase)
        .filter(TableTextPurchase.id == purchase_id)
        .first()
    )


def get_text_purchases_by_table(db: Session, table_id: str):
    return (
        db.query(TableTextPurchase)
        .filter(TableTextPurchase.table_id == table_id)
        .order_by(TableTextPurchase.created_at.asc(), TableTextPurchase.id.asc())
        .all()
    )


def create_text_purchase(
    db: Session,
    table_id: str,
    purchase: TableTextPurchaseCreate,
    user: User,
):
    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == table_id)
        .with_for_update()
        .first()
    )
    if db_table is None:
        return None

    if db_table.status == "available":
        db_table.status = "inuse"
        db_table.registered_at = datetime.now(UTC)

    db_purchase = TableTextPurchase(
        table_id=db_table.id,
        description=purchase.description,
        price=0 if db_table.from_bid else purchase.price,
        created_by_id=user.id,
        created_by_name=user.username,
    )
    db.add(db_purchase)
    db.flush()
    recalculate_table_total_price(db, db_table.id)
    db_table.purchase_summary = build_purchase_summary(db, db_table.id)
    db.commit()
    db.refresh(db_purchase)
    db.refresh(db_table)
    return db_purchase, db_table


def update_text_purchase(
    db: Session,
    purchase_id: int,
    purchase_update: TableTextPurchaseUpdate,
):
    existing = get_text_purchase(db, purchase_id)
    if existing is None:
        return None

    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == existing.table_id)
        .with_for_update()
        .first()
    )
    db_purchase = (
        db.query(TableTextPurchase)
        .filter(TableTextPurchase.id == purchase_id)
        .with_for_update()
        .first()
    )
    if db_table is None or db_purchase is None:
        return None

    if purchase_update.description is not None:
        db_purchase.description = purchase_update.description
    if purchase_update.price is not None and not db_table.from_bid:
        db_purchase.price = purchase_update.price

    db.flush()
    if not db_table.from_bid:
        recalculate_table_total_price(db, db_table.id)
    db_table.purchase_summary = build_purchase_summary(db, db_table.id)
    db.commit()
    db.refresh(db_purchase)
    db.refresh(db_table)
    return db_purchase, db_table


def delete_text_purchase(db: Session, purchase_id: int):
    existing = get_text_purchase(db, purchase_id)
    if existing is None:
        return None

    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == existing.table_id)
        .with_for_update()
        .first()
    )
    db_purchase = (
        db.query(TableTextPurchase)
        .filter(TableTextPurchase.id == purchase_id)
        .with_for_update()
        .first()
    )
    if db_table is None or db_purchase is None:
        return None

    db.delete(db_purchase)
    db.flush()
    if not db_table.from_bid:
        recalculate_table_total_price(db, db_table.id)
    db_table.purchase_summary = build_purchase_summary(db, db_table.id)
    db.commit()
    db.refresh(db_table)
    return db_table


def get_text_purchase_histories_by_history(db: Session, history_id: int):
    return (
        db.query(TableTextPurchaseHistory)
        .filter(TableTextPurchaseHistory.history_id == history_id)
        .order_by(
            TableTextPurchaseHistory.purchased_at.asc(),
            TableTextPurchaseHistory.id.asc(),
        )
        .all()
    )


# ========================
# TABLEPURCHASELOG
# ========================
def create_purchase_log(db: Session, log: TablePurchaseLogCreate):
    db_item = get_item(log.item_id, db)
    if db_item is None:
        return None
    db_user = get_user(db, log.user_id)
    if db_user is None:
        return None
    db_table = get_table(db, log.table_id)
    if db_table is None:
        return None

    db_log = TablePurchaseLog(
        table_id=log.table_id,
        item_id=db_item.id,
        item_name=db_item.item_name,
        quantity=log.quantity,
        unit_price=db_item.item_price,
        total_price=db_item.item_price * log.quantity,
        user_id=log.user_id,
        user_name=db_user.username,
        batch_id=log.batch_id,
    )

    db.add(db_log)
    db.commit()
    db.refresh(db_log)
    return db_log


def get_purchase_logs(db: Session, table_id: str):
    return (
        db.query(TablePurchaseLog).filter(TablePurchaseLog.table_id == table_id).all()
    )


def get_purchase_log(db: Session, log_id: int):
    return db.query(TablePurchaseLog).filter(TablePurchaseLog.id == log_id).first()


def delete_logs(
    db: Session,
    table_id: str,
):
    db_logs = get_purchase_logs(db, table_id)
    for log in db_logs:
        db.delete(log)

    db.commit()
    return True


def delete_log(
    db: Session,
    log_id: int,
):
    db_log = get_purchase_log(db, log_id)
    if db_log is None:
        return False
    db.delete(db_log)
    db.commit()
    return True


def delete_logs_and_purchases(
    db: Session,
    log_id: int,
):
    db_log = get_purchase_log(db, log_id)
    if db_log is None:
        return "Log not found"
    db_table = get_table(db, db_log.table_id)
    if db_table is None:
        return "Table not found"
    db_purchases = get_purchases_by_table(db, db_log.table_id)

    if db_log.set_menu_id is not None:
        # 세트 메뉴면
        db_set_menu = get_set_menu(db, db_log.set_menu_id, db_table.company_id)
        if db_set_menu is None:
            return "Set Menu not found"
        for item in db_set_menu.set_menu_items:
            db_item = get_item(item.item_id, db)
            if db_item is None:
                # 하나라도 못 찾으면 return
                db.rollback()
                return "Set Menu Item not found"
            flag = False
            for purchase in db_purchases:
                if purchase.item_id == db_item.id:
                    flag = True
                    purchase.quantity -= db_log.quantity * item.quantity
                    if purchase.quantity <= 0:
                        db.delete(purchase)
                    else:
                        purchase.total_price = purchase.unit_price * purchase.quantity
                    break
            if flag is False:
                db.rollback()
                return "Purchase not found"

    else:  # 단품
        flag = False
        db_item = get_item(db_log.item_id, db)
        if db_item is None:
            return "Item not found (single)"
        for purchase in db_purchases:
            if purchase.item_id == db_log.item_id:
                flag = True
                purchase.quantity = purchase.quantity - db_log.quantity
                if purchase.quantity <= 0:
                    db.delete(purchase)
                else:
                    purchase.total_price = purchase.unit_price * purchase.quantity
        if flag is False:
            return "Purchase not found"
    db.delete(db_log)
    db.flush()
    recalculate_table_total_price(db, db_table.id)
    db_table.purchase_summary = build_purchase_summary(db, db_table.id)
    db.commit()
    return db_table


def register_purchase(db: Session, purchases: PurchaseBatchCreate, user: User):
    db_table = get_table(db, purchases.table_id)
    if db_table is None:
        return "TABLE NOT FOUND"

    if db_table.status == "available":
        db_table.status = "inuse"
        db_table.registered_at = datetime.now(UTC)

    for purchase in purchases.items:
        # 단품
        if purchase.set_menu_id is None:
            item = get_item(purchase.item_id, db)
            if item is None:
                return "ITEM NOT FOUND"
            log_unit_price = 0 if db_table.from_bid else item.item_price
            db_log = TablePurchaseLog(
                table_id=purchases.table_id,
                item_id=item.id,
                item_name=item.item_name,
                set_menu_id=None,
                quantity=purchase.quantity,
                unit_price=log_unit_price,
                total_price=log_unit_price * purchase.quantity,
                user_id=user.id,
                user_name=user.username,
                batch_id=purchases.batch_id,
                created_at=datetime.now(UTC),
            )
            ## TablePurchase 집계 시작: 중복 구매 or not
            existing_purchase = (
                db.query(TablePurchase)
                .filter(
                    TablePurchase.item_id == item.id,
                    TablePurchase.table_id == db_table.id,
                )
                .first()
            )
            if existing_purchase is not None:
                existing_purchase.quantity += purchase.quantity
                existing_purchase.total_price = (
                    existing_purchase.quantity * item.item_price
                )
            else:
                db_purchase = TablePurchase(
                    table_id=purchases.table_id,
                    item_id=item.id,
                    item_name=item.item_name,
                    quantity=purchase.quantity,
                    unit_price=item.item_price,
                    total_price=item.item_price * purchase.quantity,
                    created_at=datetime.now(UTC),
                )
                db.add(db_purchase)
                db.flush()
            db.add(db_log)
        else:  # 세트
            set_menu = get_set_menu(db, purchase.set_menu_id, db_table.company_id)

            if set_menu is None:
                return "SET MENU NOT FOUND"
            log_unit_price = 0 if db_table.from_bid else set_menu.set_price
            db_log = TablePurchaseLog(
                table_id=purchases.table_id,
                item_id=None,
                item_name=set_menu.set_name,
                set_menu_id=purchase.set_menu_id,
                quantity=purchase.quantity,
                unit_price=log_unit_price,
                total_price=log_unit_price * purchase.quantity,
                user_id=user.id,
                user_name=user.username,
                batch_id=purchases.batch_id,
                created_at=datetime.now(UTC),
            )
            for component in set_menu.set_menu_items:
                db_item = get_item(component.item_id, db)
                if db_item is None:
                    db.rollback()
                    return "SET MENU ITEM NOT FOUND"
                existing_purchase = (
                    db.query(TablePurchase)
                    .filter(
                        TablePurchase.item_id == db_item.id,
                        TablePurchase.table_id == db_table.id,
                    )
                    .first()
                )
                if existing_purchase is not None:
                    added_quantity = purchase.quantity * component.quantity
                    existing_purchase.quantity += added_quantity
                    existing_purchase.total_price = (
                        existing_purchase.quantity * db_item.item_price
                    )
                else:
                    db_purchase = TablePurchase(
                        table_id=purchases.table_id,
                        item_id=db_item.id,
                        item_name=db_item.item_name,
                        quantity=component.quantity * purchase.quantity,
                        unit_price=db_item.item_price,
                        total_price=db_item.item_price
                        * component.quantity
                        * purchase.quantity,
                        created_at=datetime.now(UTC),
                    )
                    db.add(db_purchase)
                    db.flush()
            db.add(db_log)
    db.flush()
    if not db_table.from_bid:
        recalculate_table_total_price(db, db_table.id)
    db_table.purchase_summary = build_purchase_summary(db, db_table.id)
    db.commit()
    return {"message": "registerd purchase successfully"}


# ========================
# RESERVATION
# ========================
def register_reservation(
    db: Session, reservation_input: ReservationCreate, table_id: str, user: User
):
    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == table_id)
        .with_for_update()
        .first()
    )  # 잠금 필요
    if db_table is None:
        return "Table not found"

    top_reservation = (
        db.query(Reservation)
        .filter(Reservation.table_id == db_table.id)
        .order_by(
            Reservation.bid_price.desc().nulls_last(),  # 정렬방법.
            Reservation.id.asc(),  # 동점 시 먼저 한 놈: 현재 id가 int니까
        )
        .first()
    )

    is_company_staff = (
        user.role in {"owner", "admin", "user"}
        and user.company_id == db_table.company_id
    )

    if user.role == "customer":
        if not user.phone_verified or not user.phonenumber:
            return "PHONE VERIFICATION NEEDED"
    else:
        if not is_company_staff:
            return "PERMISSION DENIED"

    # 손님은 본인 번호, 직원 등록은 직원이 입력한 번호로 같은 손님을 식별한다.
    customer_phone = (
        user.phonenumber
        if user.role == "customer"
        else reservation_input.customer_phone
    )
    if customer_phone:  # 번호 없는 예약끼리는 같은 손님으로 보지 않는다.
        count = (
            db.query(Reservation)
            .filter(Reservation.customer_phone == customer_phone)
            .count()
        )
        if count >= 3:
            return "TOO MANY RESERVATIONS"
        existed_reservation = (
            db.query(Reservation)
            .filter(
                Reservation.customer_phone == customer_phone,
                Reservation.table_id == db_table.id,
            )
            .first()
        )
        if existed_reservation is not None:
            return "RESERVATION ALREADY EXISTS"

    db_table.reserved_at = reservation_input.reservation_time
    db_reservation = Reservation(
        table_id=table_id,
        reservation_time=reservation_input.reservation_time,
        customer_name=(
            user.username
            if user.role == "customer"
            else reservation_input.customer_name
        ),
        customer_phone=customer_phone,
        bid_price=reservation_input.bid_price,  # 가격만 입력 시
        is_fixed=reservation_input.is_fixed,
    )
    db_table.has_reservations = True
    db.add(db_reservation)
    db.flush()

    outbid_reservation = None  # 구 1등

    if top_reservation is not None and (db_reservation.bid_price or 0) > (
        top_reservation.bid_price or 0
    ):  # or 0은 bid_price가 nullable이라 미연 방지
        outbid_reservation = top_reservation

    db.commit()
    db.refresh(db_reservation)
    return db_reservation, outbid_reservation

    # 예약 하나에 여러 예약 내역이 가능하므로 id도 for문 안에서
    # for purchase in reservation_input.purchases:
    #     db_item = get_item(purchase.item_id, db)
    #     if db_item is None:
    #         db.rollback()  # 앞에 해둔 게 있기 때문에 롤백
    #         return "Item not found"
    #     now = datetime.now(UTC)
    #     db_res_purchase = ReservationPurchase(
    #         reservation_id=db_reservation.id,
    #         item_id=purchase.item_id,
    #         item_name=db_item.item_name,
    #         unit_price=db_item.item_price,
    #         quantity=purchase.quantity,
    #         total_price=db_item.item_price * purchase.quantity,
    #         created_at=now,
    #     )
    #     db.add(db_res_purchase)


def get_reservation(
    db: Session,
    reservation_id: int,
):
    return db.query(Reservation).filter(Reservation.id == reservation_id).first()


def reservation_under(db: Session, customer_phone: str | None):
    return (
        db.query(Reservation)
        .filter(
            Reservation.customer_phone == customer_phone,
            Reservation.is_fixed.is_(True),
            Reservation.arrival_at.is_(None),
        )
        .first()
    )


def get_reservations_by_table(
    db: Session,
    table_id: str,
):
    return db.query(Reservation).filter(Reservation.table_id == table_id).all()


def update_reservation(
    db: Session,
    reservation_update: ReservationUpdate,
    reservation_id: int,
    request_user_id: str,  # 요청자
):
    db_reservation = get_reservation(db, reservation_id)
    # db_table = get_table(db, db_reservation.table_id)
    # 레이스컨디션 방지를 위해 아래와 같이 작성: with_for_update -> commit 까지 db 잠금
    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == db_reservation.table_id)
        .with_for_update()
        .first()
    )
    db.refresh(db_reservation)
    # 잠금 이후 다시 읽는 이유: 다른 요청이 같은 예약을 변경했을 수도 있기 때문!
    just_fixed = False
    outbid_reservation = None

    db_user = get_user(db, request_user_id)  # 현재 요청자 누군지
    if db_user is None:
        return "CURRENT USER NOT FOUND"
    is_oneself = (
        db_reservation.customer_phone == db_user.phonenumber
    )  # 폰 번호로 사람 식별
    is_company_staff = (
        db_user.role in {"owner", "admin", "user"}
        and db_user.company_id == db_table.company_id
    )
    if not (is_company_staff or is_oneself):
        return "PERMISSION DENIED"

    if reservation_update.is_fixed is True:
        # 중복 등록 막는 핵심 코드
        existing_fixed = (
            db.query(Reservation)
            .filter(
                Reservation.table_id == db_reservation.table_id,
                Reservation.is_fixed.is_(True),  # == true도 되지만 약간의 차이가 있음.
                Reservation.id != reservation_id,
                # 같은 테이블에서 현재 수정 중인 예약을 제외한 다른 확정 예약이 있는가?
            )
            .first()
        )
        if existing_fixed is not None:
            db.rollback()
            return "FIXED RESERVATION ALREADY EXISTS"

    # 테이블 이동 검사: 확정 예약은 이동 불가, 같은 매장 + 확정 예약 없는 테이블로만 이동 가능
    db_to_table = None
    if (
        reservation_update.table_id is not None
        and reservation_update.table_id != db_reservation.table_id
    ):
        if db_reservation.is_fixed or reservation_update.is_fixed is True:
            db.rollback()
            return "FIXED RESERVATION CANNOT MOVE"
        db_to_table = (
            db.query(TableMaster)
            .filter(TableMaster.id == reservation_update.table_id)
            .with_for_update()
            .first()
        )
        if db_to_table is None:
            db.rollback()
            return "TABLE NOT FOUND"
        if db_to_table.company_id != db_table.company_id:
            db.rollback()
            return "PERMISSION DENIED"
        # 입찰 가능(bid_available)하고 확정 예약(is_reserved)이 없는 테이블로만 이동
        if db_to_table.is_reserved:
            db.rollback()
            return "TABLE ALREADY RESERVED"
        if not db_to_table.bid_available:
            db.rollback()
            return "MOVE TABLE BID NOT AVAILABLE"
        to_table_fixed = (
            db.query(Reservation)
            .filter(
                Reservation.table_id == db_to_table.id,
                Reservation.is_fixed.is_(True),
            )
            .first()
        )
        if to_table_fixed is not None:
            db.rollback()
            return "TABLE ALREADY RESERVED"

    changed_tables = []
    if reservation_update.reservation_time is not None:
        db_reservation.reservation_time = reservation_update.reservation_time
        # db_table.reserved_at = reservation_update.reservation_time
    if reservation_update.customer_name is not None:
        db_reservation.customer_name = reservation_update.customer_name
    if reservation_update.customer_phone is not None:
        db_reservation.customer_phone = reservation_update.customer_phone
    if db_to_table is not None:
        db_from_table = db_table
        db_reservation.table_id = db_to_table.id
        db.flush()
        # 등록/삭제와 같은 기준으로 테이블 예약 상태 재계산
        db_to_table.has_reservations = True
        db_to_table.reserved_at = db_reservation.reservation_time
        if not get_reservations_by_table(db, db_from_table.id):
            db_from_table.has_reservations = False
            db_from_table.reserved_at = None
        changed_tables.append(db_to_table)  # 이동한 테이블도 웹소켓 갱신
        db_table = db_to_table  # 이후 금액 비교는 이동한 테이블 기준
    if reservation_update.bid_price is not None:
        top_reservation = (
            db.query(Reservation)
            .filter(Reservation.table_id == db_table.id)
            .order_by(
                Reservation.bid_price.desc().nulls_last(),
                Reservation.id.asc(),
            )
            .first()
        )
        if (
            top_reservation is not None
            and top_reservation.id != db_reservation.id
            and reservation_update.bid_price > (db_reservation.bid_price or 0)
            and reservation_update.bid_price > (top_reservation.bid_price or 0)
        ):
            outbid_reservation = top_reservation
        db_reservation.bid_price = reservation_update.bid_price
    if (
        reservation_update.is_fixed is not None
        and is_company_staff
        and reservation_update.is_fixed != db_reservation.is_fixed  # 수락 / 취소
    ):
        db_reservation.is_fixed = reservation_update.is_fixed
        db_table.is_reserved = reservation_update.is_fixed
        if reservation_update.is_fixed:  # 비딩 수락이면
            db_reservation.fixed_at = datetime.now(UTC)
            db_reservation.fixed_by = db_user.id
            just_fixed = True
            db_table.from_bid = True
            db_table.base_price = db_reservation.bid_price or 0
            db_table.total_price = db_table.base_price
            db_bid_history = BidHistory(
                company_id=db_table.company_id,
                company_name=db_table.company.name,
                table_id=db_table.id,
                table_name=db_table.tablename,
                reservation_id=db_reservation.id,
                min_price=db_table.least_bid_price or 0,
                bid_price=db_reservation.bid_price or 0,
                extra_income=(db_reservation.bid_price or 0)
                - (db_table.least_bid_price or 0),
            )
            db.add(db_bid_history)
        else:  # 취소면
            db_reservation.fixed_at = None
            db_reservation.arrival_at = None
            db_table.from_bid = False
            db_table.base_price = 0
            db_table.total_price = 0
            bid_history = db.query(BidHistory).filter(BidHistory.reservation_id == db_reservation.id).first()
            if bid_history is not None:
                db.delete(bid_history)
        if db_table.is_reserved:
            changed_tables = delete_fixed_users_reservations(db, db_reservation)
    if db_reservation.is_fixed and reservation_update.arrival_at is not None:
        db_reservation.arrival_at = reservation_update.arrival_at

    db.commit()
    db.refresh(db_reservation)
    return db_reservation, changed_tables, just_fixed, outbid_reservation


def delete_fixed_users_reservations(
    db: Session,
    reservation: Reservation,
):
    changed_tables = []
    changed_table_ids = set()
    # 같은 손님은 번호로 찾는다. SLIP도 휴대전화 인증 번호(외국인은 사람마다 다른 '이메일 인증 #태그')를 쓴다.
    # 번호 없이 직원이 등록한 예약끼리 서로 지워지지 않도록 빈 번호는 건너뛴다.
    if not reservation.customer_phone:
        return changed_tables
    reservations_left = (
        db.query(Reservation)
        .filter(
            Reservation.customer_phone == reservation.customer_phone,
            Reservation.id != reservation.id,
        )
        .all()
    )

    for reservation in reservations_left:
        db_table = get_table(db, reservation.table_id)
        if db_table is None:
            continue
        db.delete(reservation)
        db.flush()
        if db_table.id not in changed_table_ids:
            changed_tables.append(db_table)
            changed_table_ids.add(db_table.id)
        db_left_reservations = get_reservations_by_table(db, db_table.id)
        if not db_left_reservations:
            db_table.has_reservations = False
            db_table.is_reserved = False
            db_table.reserved_at = None
    return changed_tables
    # 예약이 삭제된 테이블 리스트 반환


def get_top_bid(db: Session, table_id: str):
    bids = get_reservations_by_table(db, table_id)
    if not bids:
        return None
    # 동일 금액 -> 선착순 판단위해 min
    return min(
        bids,
        key=lambda bid: (
            -(bid.bid_price or 0),  # min이니까 반대로 하기 위해 -
            bid.created_at,
            bid.id,
        ),
    )


def fix_top_bid(
    db: Session,
    db_table: TableMaster,
    top_bid: Reservation,
    fixed_by: str,
):
    # 최고 입찰 확정 공통 처리(전체 수락 / 자동 수락 / 노쇼 후 다음 예약). 커밋은 호출자가 한다.
    db_bid_history = BidHistory(
        company_id=db_table.company_id,
        company_name=db_table.company.name,
        table_id=db_table.id,
        table_name=db_table.tablename,
        reservation_id=top_bid.id,
        min_price=db_table.least_bid_price or 0,
        bid_price=top_bid.bid_price or 0,
        extra_income=(top_bid.bid_price or 0) - (db_table.least_bid_price or 0),
    )
    db.add(db_bid_history)

    top_bid.is_fixed = True
    db_table.is_reserved = True
    db_table.from_bid = True
    db_table.base_price = top_bid.bid_price or 0
    db_table.total_price = db_table.base_price
    top_bid.fixed_at = datetime.now(UTC)
    top_bid.fixed_by = fixed_by
    return delete_fixed_users_reservations(db, top_bid)


SYSTEM_USER_ID = "system"  # 스케줄러 자동 처리의 fixed_by


def _fixed_alimtalk_job(db_company: Company, db_table: TableMaster, top_bid: Reservation):
    # 세션이 닫힌 뒤 알림톡을 보내므로 필요한 값만 꺼내 둔다.
    return {
        "phone": top_bid.customer_phone,
        "company_name": db_company.name,
        "tablename": db_table.tablename,
        "reservation_time": top_bid.reservation_time,
    }


def is_auto_allow_due(db_company: Company, now_kst: datetime) -> bool:
    end_at = db_company.bid_end_at
    return (
        now_kst.isoweekday() in (db_company.bid_days or [])
        and end_at is not None
        and (now_kst.hour, now_kst.minute) == (end_at.hour, end_at.minute)
    )


def auto_allow_bids(db: Session, now_kst: datetime):
    """auto_allow 매장: bid_days인 날 bid_end_at(분 단위)에 전체 수락과 같은 처리를 한다.
    매분 실행되며 마감 시각과 같은 분일 때만 동작한다. 확정 알림톡 정보 목록을 반환."""
    alimtalk_jobs = []
    companies = db.query(Company).filter(Company.auto_allow.is_(True)).all()
    for db_company in companies:
        if not is_auto_allow_due(db_company, now_kst):
            continue
        try:
            db_tables = (
                db.query(TableMaster)
                .filter(
                    TableMaster.company_id == db_company.id,
                    TableMaster.is_reserved.is_(False),
                )
                .with_for_update()
                .all()
            )
            company_jobs = []
            for db_table in db_tables:
                top_bid = get_top_bid(db, db_table.id)
                if top_bid is None:
                    continue
                fix_top_bid(db, db_table, top_bid, SYSTEM_USER_ID)
                company_jobs.append(_fixed_alimtalk_job(db_company, db_table, top_bid))
            db.commit()
            alimtalk_jobs.extend(company_jobs)
        except Exception as e:
            db.rollback()
            print(f"[Auto Allow Error] company_id: {db_company.id}, e: {e}")
    return alimtalk_jobs


AUTO_SHIFT_GRACE = timedelta(minutes=10)


def auto_shift_reservations(db: Session):
    """auto_shift 매장: 확정 예약이 예약 시간 10분이 지나도 입장하지 않으면 노쇼 처리하고
    같은 테이블의 다음 최고 입찰을 확정한다. 노쇼/확정 알림톡 정보를 반환."""
    now = datetime.now(UTC)
    noshow_jobs = []
    fixed_jobs = []
    candidate_ids = [
        reservation_id
        for (reservation_id,) in db.query(Reservation.id)
        .join(TableMaster, TableMaster.id == Reservation.table_id)
        .join(Company, Company.id == TableMaster.company_id)
        .filter(
            Company.auto_shift.is_(True),
            Reservation.is_fixed.is_(True),
            Reservation.reservation_time.isnot(None),
            Reservation.reservation_time <= now - AUTO_SHIFT_GRACE,
        )
        .all()
    ]
    for reservation_id in candidate_ids:
        try:
            db_reservation = get_reservation(db, reservation_id)
            if db_reservation is None:
                continue
            db_table = (
                db.query(TableMaster)
                .filter(TableMaster.id == db_reservation.table_id)
                .with_for_update()
                .first()
            )
            # 잠금 이후 다시 읽기: 그 사이 입장/삭제/확정 취소됐을 수 있다.
            db_reservation = (
                db.query(Reservation)
                .filter(Reservation.id == reservation_id)
                .populate_existing()
                .first()
            )
            if db_table is None or db_reservation is None or not db_reservation.is_fixed:
                db.rollback()
                continue
            # 예약 시간이 이미 지난 다음 예약이 확정되자마자 노쇼되지 않도록 확정 시각 기준으로도 10분을 준다.
            deadline = max(
                _as_utc(db_reservation.reservation_time),
                _as_utc(db_reservation.fixed_at or db_reservation.reservation_time),
            ) + AUTO_SHIFT_GRACE
            if now < deadline:
                db.rollback()
                continue

            db_company = db_table.company
            noshow_user = apply_no_show(db, db_reservation, db_table)
            company_fixed_job = None
            next_bid = get_top_bid(db, db_table.id)
            if next_bid is not None:
                fix_top_bid(db, db_table, next_bid, SYSTEM_USER_ID)
                company_fixed_job = _fixed_alimtalk_job(db_company, db_table, next_bid)
            db.commit()

            if noshow_user is not None:
                noshow_jobs.append(
                    {
                        "phone": noshow_user.phonenumber,
                        "company_name": db_company.name,
                        "tablename": db_table.tablename,
                    }
                )
            if company_fixed_job is not None:
                fixed_jobs.append(company_fixed_job)
        except Exception as e:
            db.rollback()
            print(f"[Auto Shift Error] reservation_id: {reservation_id}, e: {e}")
    return noshow_jobs, fixed_jobs


def apply_no_show(db: Session, db_reservation: Reservation, db_table: TableMaster):
    # 노쇼 공통 처리(직원 노쇼 / 자동 노쇼). 커밋은 호출자가 한다. 노쇼 카운트가 오른 손님 User 반환.
    reservation_user = (
        db.query(User)
        .filter(User.phonenumber == db_reservation.customer_phone)
        .first()
    )
    noshow_user = None
    if reservation_user is not None and reservation_user.role == "customer":
        reservation_user.no_show += 1
        noshow_user = reservation_user

    bid_history = db.query(BidHistory).filter(BidHistory.reservation_id == db_reservation.id).first()
    if bid_history is not None:
        db.delete(bid_history)

    db_table.from_bid = False
    db_table.base_price = 0
    db_table.total_price = 0

    db.delete(db_reservation)
    db.flush()
    db_left_reservations = get_reservations_by_table(db, db_table.id)
    if not db_left_reservations:
        db_table.has_reservations = False
        db_table.is_reserved = False
        db_table.reserved_at = None
    db_table.is_reserved = False
    return noshow_user


def no_show(db: Session, reservation_id: int, user: User):
    db_reservation = get_reservation(db, reservation_id)
    if not db_reservation.is_fixed:
        return "NOT A FIXED RESERVATION"

    db_table = get_table(db, db_reservation.table_id)
    if db_table is None:
        return "TABLE NOT FOUND"
    ## 스태프만 노쇼 처리할 수 있게 안전장치 설정
    is_company_staff = (
        user.role in {"owner", "admin", "user"}
        and user.company_id == db_table.company_id
    )
    if not is_company_staff:
        return "PERMISSION DENIED"

    apply_no_show(db, db_reservation, db_table)
    db.commit()
    return db_table  # 최신화된 테이블 정보 보냄. 그래야 웹소켓에 씀


def delete_reservation(
    db: Session,
    reservation_id: int,
    request_user_id: str,
):
    db_reservation = get_reservation(db, reservation_id)
    if db_reservation is None:
        return "RESERVATION NOT FOUND"

    db_table = get_table(db, db_reservation.table_id)
    if db_table is None:
        return "TABLE NOT FOUND"
    db_user = get_user(db, request_user_id)  # 요청자 누군지
    if db_user is None:
        return "CURRENT USER NOT FOUND"
    is_oneself = db_reservation.customer_phone == db_user.phonenumber
    is_company_staff = (
        db_user.role in {"owner", "admin", "user"}
        and db_user.company_id == db_table.company_id
    )

    if not (is_company_staff or is_oneself):
        return "PERMISSION DENIED"
    
    bid_history = db.query(BidHistory).filter(BidHistory.reservation_id == db_reservation.id).first()
    if bid_history is not None:
        db.delete(bid_history)
        db_table.from_bid = False
        db_table.base_price = 0
        db_table.total_price = 0

    db.delete(db_reservation)
    db.flush()
    db_left_reservations = get_reservations_by_table(db, db_table.id)
    db_table.is_reserved = any(r.is_fixed for r in db_left_reservations)
    if not db_left_reservations:
        db_table.has_reservations = False
        db_table.reserved_at = None
    db.commit()
    return db_table  # 최신화된 테이블 정보 보냄. 그래야 웹소켓에 씀


# ========================
# SLIP 손님 입찰 (서버 간 호출 전용). 손님 식별은 customer_phone(직원이 등록한 예약 포함).
# ========================
SLIP_MAX_BIDS = 3
SLIP_CHANGE_LOCK = timedelta(hours=1)  # 도착 1시간 전부터 취소·시간 변경 불가 (금액 변경은 가능)


def _as_utc(value: datetime) -> datetime:
    # 시간대 없는 값(SQLite 등)은 UTC로 본다.
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _slip_bid_closed(db_table: TableMaster) -> bool:
    return (
        db_table.bid_end_at is not None
        and datetime.now(UTC) >= _as_utc(db_table.bid_end_at)
    )


def _slip_change_locked(db_reservation: Reservation) -> bool:
    return (
        db_reservation.reservation_time is not None
        and _as_utc(db_reservation.reservation_time)
        <= datetime.now(UTC) + SLIP_CHANGE_LOCK
    )


def _slip_top_reservation(db: Session, table_id: str, exclude_id: Optional[int] = None):
    query = db.query(Reservation).filter(Reservation.table_id == table_id)
    if exclude_id is not None:
        query = query.filter(Reservation.id != exclude_id)
    return query.order_by(
        Reservation.bid_price.desc().nulls_last(),
        Reservation.id.asc(),
    ).first()


def get_reservation_counts_by_company(db: Session, company_id: str) -> dict:
    rows = (
        db.query(Reservation.table_id, func.count(Reservation.id))
        .join(TableMaster, TableMaster.id == Reservation.table_id)
        .filter(TableMaster.company_id == company_id)
        .group_by(Reservation.table_id)
        .all()
    )
    return {table_id: count for table_id, count in rows}


def get_slip_reservations(db: Session, customer_phone: str):
    return (
        db.query(Reservation)
        .filter(Reservation.customer_phone == customer_phone)
        .order_by(Reservation.created_at.asc())
        .all()
    )


def register_slip_reservation(
    db: Session,
    table_id: str,
    company_id: str,
    slip_user_id: str,
    bid_price: int,
    reservation_time: datetime,
    customer_name: str,
    customer_phone: str,
):
    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == table_id)
        .with_for_update()
        .first()
    )  # 잠금 필요
    if db_table is None or db_table.company_id != company_id:
        return "TABLE NOT FOUND"
    if not db_table.bid_available or db_table.is_reserved:
        return "BID NOT AVAILABLE"
    if _slip_bid_closed(db_table):
        return "BID CLOSED"
    if bid_price < (db_table.least_bid_price or 0):
        return "PRICE TOO LOW"

    # 한 매장에는 한 건만 신청할 수 있다(직원이 같은 번호로 등록한 예약 포함).
    same_company_reservation = (
        db.query(Reservation)
        .join(TableMaster, TableMaster.id == Reservation.table_id)
        .filter(
            Reservation.customer_phone == customer_phone,
            TableMaster.company_id == company_id,
        )
        .first()
    )
    if same_company_reservation is not None:
        return "ALREADY IN COMPANY"

    count = (
        db.query(Reservation)
        .filter(Reservation.customer_phone == customer_phone)
        .count()
    )
    if count >= SLIP_MAX_BIDS:
        return "TOO MANY RESERVATIONS"
    existed_reservation = (
        db.query(Reservation)
        .filter(
            Reservation.customer_phone == customer_phone,
            Reservation.table_id == db_table.id,
        )
        .first()
    )
    if existed_reservation is not None:
        return "RESERVATION ALREADY EXISTS"

    top_reservation = _slip_top_reservation(db, db_table.id)

    db_table.reserved_at = reservation_time
    db_reservation = Reservation(
        table_id=table_id,
        reservation_time=reservation_time,
        customer_name=customer_name,
        customer_phone=customer_phone,
        bid_price=bid_price,
        is_fixed=False,
        slip_user_id=slip_user_id,
    )
    db_table.has_reservations = True
    db.add(db_reservation)
    db.flush()

    outbid_reservation = None  # 구 1등
    if top_reservation is not None and bid_price > (top_reservation.bid_price or 0):
        outbid_reservation = top_reservation

    db.commit()
    db.refresh(db_reservation)
    return db_reservation, outbid_reservation


def update_slip_reservation(
    db: Session,
    reservation_id: int,
    customer_phone: str,
    bid_price: Optional[int],
    reservation_time: Optional[datetime],
):
    db_reservation = get_reservation(db, reservation_id)
    if db_reservation is None or db_reservation.customer_phone != customer_phone:
        return "RESERVATION NOT FOUND"
    db_table = (
        db.query(TableMaster)
        .filter(TableMaster.id == db_reservation.table_id)
        .with_for_update()
        .first()
    )
    db.refresh(db_reservation)
    if db_table is None:
        return "TABLE NOT FOUND"
    # 도착 1시간 전부터는 시간 변경 불가(시간을 미뤄 취소 잠금을 피하는 것 방지). 금액은 변경 가능.
    if reservation_time is not None and _slip_change_locked(db_reservation):
        return "CHANGE LOCKED"

    outbid_reservation = None
    if bid_price is not None and bid_price != db_reservation.bid_price:
        if db_reservation.is_fixed:
            return "ALREADY FIXED"
        if _slip_bid_closed(db_table):
            return "BID CLOSED"
        if bid_price < (db_table.least_bid_price or 0):
            return "PRICE TOO LOW"
        top_reservation = _slip_top_reservation(db, db_table.id, db_reservation.id)
        if (
            top_reservation is not None
            and bid_price > (db_reservation.bid_price or 0)
            and bid_price > (top_reservation.bid_price or 0)
        ):
            outbid_reservation = top_reservation
        db_reservation.bid_price = bid_price

    if reservation_time is not None:
        db_reservation.reservation_time = reservation_time

    db.commit()
    db.refresh(db_reservation)
    return db_reservation, db_table, outbid_reservation


def delete_slip_reservation(db: Session, reservation_id: int, customer_phone: str):
    db_reservation = get_reservation(db, reservation_id)
    if db_reservation is None or db_reservation.customer_phone != customer_phone:
        return "RESERVATION NOT FOUND"
    db_table = get_table(db, db_reservation.table_id)
    if db_table is None:
        return "TABLE NOT FOUND"
    # 확정된 예약은 손님(SLIP)이 취소할 수 없다. 취소가 필요하면 업장이 직원 앱에서 처리한다.
    if db_reservation.is_fixed:
        return "ALREADY FIXED"
    # 같은 테이블이 다른 손님으로 확정됐으면 내 신청은 의미가 없으니 도착 1시간 전 잠금과 상관없이 지울 수 있다.
    taken_by_other = any(
        r.is_fixed and r.id != db_reservation.id
        for r in get_reservations_by_table(db, db_table.id)
    )
    if not taken_by_other and _slip_change_locked(db_reservation):
        return "CHANGE LOCKED"

    was_fixed = db_reservation.is_fixed
    # 아래는 delete_reservation과 같은 처리
    bid_history = db.query(BidHistory).filter(BidHistory.reservation_id == db_reservation.id).first()
    if bid_history is not None:
        db.delete(bid_history)
        db_table.from_bid = False
        db_table.base_price = 0
        db_table.total_price = 0

    db.delete(db_reservation)
    db.flush()
    db_left_reservations = get_reservations_by_table(db, db_table.id)
    db_table.is_reserved = any(r.is_fixed for r in db_left_reservations)
    if not db_left_reservations:
        db_table.has_reservations = False
        db_table.reserved_at = None
    db.commit()
    return db_table, was_fixed


# ========================
# ReservationPurchase: table_id 접근 위해서는 Reservation을 거쳐야 함.
# ========================
def create_res_purchase(db: Session, res_purchase: ReservationPurchaseCreate):
    db_reservation = get_reservation(db, res_purchase.reservation_id)
    if db_reservation is None:
        return None
    db_item = get_item(res_purchase.item_id, db)
    if db_item is None:
        return None
    item_name = db_item.item_name
    unit_price = db_item.item_price
    table_id = db_reservation.table_id

    db_res_purchase = ReservationPurchase(
        reservation_id=res_purchase.reservation_id,
        item_id=res_purchase.item_id,
        quantity=res_purchase.quantity,
        item_name=item_name,
        unit_price=unit_price,
        total_price=unit_price * res_purchase.quantity,
    )
    db.add(db_res_purchase)
    db.flush()

    recalculate_res_table_total_price(db, table_id)

    db.commit()
    db.refresh(db_res_purchase)
    return db_res_purchase


def get_res_purchase(
    db: Session,
    res_purchase_id: int,
):
    return (
        db.query(ReservationPurchase)
        .filter(ReservationPurchase.id == res_purchase_id)
        .first()
    )


def get_res_purchases_by_table(
    db: Session,
    table_id: str,
):
    return (
        db.query(ReservationPurchase)
        .join(Reservation)
        .filter(Reservation.table_id == table_id)
        .all()
    )
    ## 무조건 조인할 때는 이런 식으로


def get_res_purchases_by_reservation(
    db: Session,
    reservation_id: int,
):
    return (
        db.query(ReservationPurchase)
        .filter(ReservationPurchase.reservation_id == reservation_id)
        .all()
    )


def update_res_purchase(
    db: Session, res_purchase_id: int, res_purchase_update: ReservationPurchaseUpdate
):
    db_res_purchase = get_res_purchase(db, res_purchase_id)
    if db_res_purchase is None:
        return None

    if res_purchase_update.item_id is not None:
        new_item = get_item(res_purchase_update.item_id, db)
        if new_item is None:
            return None
        db_res_purchase.item_id = new_item.id
        db_res_purchase.item_name = new_item.item_name
        db_res_purchase.unit_price = new_item.item_price

    if res_purchase_update.quantity is not None:
        db_res_purchase.quantity = res_purchase_update.quantity

    # 품목별 총 가격 다시 계산
    db_res_purchase.total_price = db_res_purchase.unit_price * db_res_purchase.quantity

    db_reservation = get_reservation(db, db_res_purchase.reservation_id)
    table_id = db_reservation.table_id
    ## Relation 이용하면
    ## table_id = db_res_purchase.reservation.table_id
    ## 이렇게 됨.

    recalculate_res_table_total_price(db, table_id)

    db.commit()
    db.refresh(db_res_purchase)
    return db_res_purchase


def delete_res_purchase(
    db: Session,
    res_purchase_id: int,
):
    db_res_purchase = get_res_purchase(db, res_purchase_id)
    if db_res_purchase is None:
        return None

    db_reservation = get_reservation(db, db_res_purchase.reservation_id)
    table_id = db_reservation.table_id if db_reservation is not None else None

    db.delete(db_res_purchase)
    db.flush()
    if table_id is not None:
        recalculate_res_table_total_price(db, table_id)
    else:
        return False
    db.commit()
    return True


def reservation_check_in(db: Session, reservation_id: int):
    db_reservation = get_reservation(db, reservation_id)  # 유효성 체크는 메인에서
    db_res_purchases = (
        db.query(ReservationPurchase)
        .filter(ReservationPurchase.reservation_id == reservation_id)
        .all()
    )
    # 없으면 [] -> 아래의 For문은 돌지 않는다.

    table_id = db_reservation.table_id  # String
    db_table = get_table(db, table_id)  # Table 객체
    if db_table is None:
        return None
    if db_table.status != "available":  # 빈 테이블인지 체크
        return "TABLE_NOT_AVAILABLE"

    ##################################
    ##### TablePurchaseLog 생성해야됨
    ##################################

    # res_purchase 개수 (즉 품목 개수) 만큼 tablepurchase생성
    for purchase in db_res_purchases:
        db_purchase = TablePurchase(
            table_id=table_id,
            item_id=purchase.item_id,
            item_name=purchase.item_name,
            quantity=purchase.quantity,
            unit_price=purchase.unit_price,
            total_price=purchase.total_price,
            created_at=datetime.now(UTC),
        )
        db.add(db_purchase)
    db.delete(db_reservation)
    db.flush()
    reservationEmpty = False
    reservations_left = get_reservations_by_table(db, db_table.id)

    if not reservations_left:
        reservationEmpty = True
    # TableMaster 변경: 1회
    db_table.customer = db_reservation.customer_name
    db_table.phonenumber = db_reservation.customer_phone
    db_table.status = "inuse"
    db_table.has_reservations = not reservationEmpty
    db_table.is_reserved = False
    db_table.purchase_summary = [
        ", ".join(
            f"{purchase.item_name} {purchase.quantity}" for purchase in db_res_purchases
        )
    ]
    db_table.registered_at = datetime.now(UTC)
    db_table.reserved_at = (
        min(reservation.reservation_time for reservation in reservations_left)
        if reservations_left
        else None
    )
    if not db_table.from_bid:
        recalculate_table_total_price(db, table_id)
    db.commit()
    db.refresh(db_table)
    return db_table


# ========================
# TableOut, History
# ========================
def table_out(
    db: Session,
    table_id: str,
    closed_reason: str = "manual_out",
):
    db_table = get_table(db, table_id)  # 해당 테이블 가져옴
    if db_table is None:
        return None
    if db_table.status != "inuse":
        return "TABLE_NOT_USING"

    db_purchases = get_purchases_by_table(db, table_id)
    db_text_purchases = get_text_purchases_by_table(db, table_id)
    # 해당 테이블의 구매 리스트 ex. 호세3, 모엣1, 잭다니엘2 ...
    # 아웃 시킬 때 db에서 내역을 날린다면, 현재 사용 중인 기록만 남게 됨.

    out_at = datetime.now(UTC)
    business_date_source = db_table.registered_at or out_at
    # 총 금액이 0인 테이블(서비스 테이블 등)은 히스토리를 남기지 않음
    should_create_history = (db_table.total_price or 0) > 0

    db_history = None
    if should_create_history:
        db_history = TableHistory(
            table_id=table_id,
            tablename=db_table.tablename,
            section=db_table.section,
            customer_name=db_table.customer,
            customer_phone=db_table.phonenumber,
            persons=db_table.persons,
            remark=db_table.remark,
            user_id=db_table.user_id,
            user_name=db_table.user_name,
            company_id=db_table.company_id,
            registered_at=db_table.registered_at,
            out_at=out_at,
            business_date=get_business_date(business_date_source),
            closed_reason=closed_reason,
            purchase_summary=db_table.purchase_summary,
        )

        db.add(db_history)
        db.flush()

    db_notification = Notification(
        company_id=db_table.company_id,
        title=f"테이블 아웃",
        body=f"{db_table.tablename}번 테이블이 아웃 처리 되었습니다.",
        type="OUT",
    )

    db.add(db_notification)
    db.flush()

    for purchase in db_purchases:
        if db_history is not None:
            db_history_purchase = TableHistoryPurchase(
                history_id=db_history.id,
                item_id=purchase.item_id,
                item_name=purchase.item_name,
                quantity=purchase.quantity,
                unit_price=purchase.unit_price,
                total_price=purchase.total_price,
                created_at=datetime.now(UTC),
            )
            db.add(db_history_purchase)

    for purchase in db_text_purchases:
        if db_history is not None:
            db_text_purchase_history = TableTextPurchaseHistory(
                history_id=db_history.id,
                description=purchase.description,
                price=purchase.price,
                created_by_id=purchase.created_by_id,
                created_by_name=purchase.created_by_name,
                purchased_at=purchase.created_at,
            )
            db.add(db_text_purchase_history)

    # 이제 구매 내역 지우기
    for purchase in db_purchases:
        db.delete(purchase)
    for purchase in db_text_purchases:
        db.delete(purchase)

    db_logs = get_purchase_logs(db, table_id)
    for log in db_logs:
        if db_history is not None:
            db_log_history = LogHistory(
                history_id=db_history.id,
                table_id=log.table_id,
                item_id=log.item_id,
                set_menu_id=log.set_menu_id,
                item_name=log.item_name,
                batch_id=log.batch_id,
                user_id=log.user_id,
                user_name=log.user_name,
                quantity=log.quantity,
                unit_price=log.unit_price,
                total_price=log.quantity * log.unit_price,
            )
            db.add(db_log_history)
        db.delete(log)
        db.flush()

    # 테이블 초기화
    db_table.status = "available"
    db_table.customer = ""
    db_table.phonenumber = ""
    db_table.persons = 0
    db_table.remark = ""
    db_table.total_price = 0
    db_table.base_price = 0
    db_table.purchase_summary = []
    db_table.registered_at = None
    db_table.user_id = None
    db_table.user_name = None
    db_table.timer_started_at = None
    db_table.timer_end_at = None
    db_table.timer_alert_sent_at = None
    db_table.from_bid = False

    db.commit()
    return db_history or "HISTORY_SKIPPED"


def get_history(
    db: Session,
    history_id: int,
):
    return db.query(TableHistory).filter(TableHistory.id == history_id).first()


def get_histories_by_table_and_business_date(
    db: Session, table_id: str, start_time: datetime, end_time: datetime
):
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=KST)
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=KST)

    start_time = start_time.astimezone(UTC)
    end_time = end_time.astimezone(UTC)

    return (
        db.query(TableHistory)
        .filter(
            TableHistory.table_id == table_id,
            TableHistory.out_at >= start_time,
            TableHistory.out_at <= end_time,
        )
        .order_by(TableHistory.out_at.desc())
        .all()
    )


def get_histories_by_company_and_time_range(
    db: Session, company_id: str, start_time: datetime, end_time: datetime
):
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=KST)
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=KST)

    return (
        db.query(TableHistory)
        .filter(
            TableHistory.company_id == company_id,
            TableHistory.out_at >= start_time.astimezone(UTC),
            TableHistory.out_at <= end_time.astimezone(UTC),
        )
        .order_by(TableHistory.out_at.desc())
        .all()
    )


def get_histories_by_company_and_business_date(
    db: Session,
    company_id: str,
    target_business_date: date,
):
    return (
        db.query(TableHistory)
        .filter(
            TableHistory.company_id == company_id,
            TableHistory.business_date == target_business_date,
        )
        .order_by(TableHistory.out_at.desc())
        .all()
    )


def get_history_purchase(
    db: Session,
    history_purchase_id: int,
):
    return (
        db.query(TableHistoryPurchase)
        .filter(TableHistoryPurchase.id == history_purchase_id)
        .first()
    )


def get_history_purchases_by_table(
    db: Session,
    table_id: str,
    start_time: datetime,
    end_time: datetime,
):
    return (
        db.query(TableHistoryPurchase)
        .join(TableHistory)
        .filter(TableHistory.table_id == table_id)
        .all()
    )
    ## 만약 Model.py에 relationship이 없으면
    ## .join(TableHistory, TableHistoryPurchase.history_id == TableHistory.id)
    ## 이렇게 써야함.


def get_history_purchases_by_history(db: Session, history_id: int):
    return (
        db.query(TableHistoryPurchase)
        .filter(TableHistoryPurchase.history_id == history_id)
        .all()
    )


def reregister_table(
    db: Session,
    history_id: int,
    table_id: str,
):
    db_history = get_history(db, history_id)
    if db_history is None:
        return "History not found"
    if db_history.re_registered_at is not None:
        return "History already re-registered"

    db_history_purchases = get_history_purchases_by_history(db, history_id)
    db_text_purchase_histories = get_text_purchase_histories_by_history(db, history_id)

    db_table = get_table(db, table_id)
    if db_table is None:
        return "Table not found"

    if db_table.status == "inuse":
        return "Table already in use"

    db_log_histories = get_log_histories(db, db_history.id)
    if not db_log_histories and not db_text_purchase_histories:
        return "Log not found"

    # 일반 정보 옮기기
    db_table.customer = db_history.customer_name
    db_table.persons = db_history.persons
    db_table.phonenumber = db_history.customer_phone
    db_table.remark = (
        f"{db_history.tablename}번 재등록"
        if not db_history.remark
        else f"{db_history.remark}, {db_history.tablename}번 재등록"
    )
    db_table.status = "inuse"
    db_table.registered_at = db_history.registered_at
    db_table.purchase_summary = db_history.purchase_summary
    # 구매 정보 옮기기
    for hp in db_history_purchases:
        db_purchase = TablePurchase(
            table_id=db_table.id,
            item_id=hp.item_id,
            item_name=hp.item_name,
            quantity=hp.quantity,
            unit_price=hp.unit_price,
            total_price=hp.quantity * hp.unit_price,
        )
        db.add(db_purchase)
    for text_purchase in db_text_purchase_histories:
        db_text_purchase = TableTextPurchase(
            table_id=db_table.id,
            description=text_purchase.description,
            price=text_purchase.price,
            created_by_id=text_purchase.created_by_id,
            created_by_name=text_purchase.created_by_name,
            created_at=text_purchase.purchased_at,
        )
        db.add(db_text_purchase)
    total_price = sum(
        hp.unit_price * hp.quantity for hp in db_history_purchases
    ) + sum(purchase.price for purchase in db_text_purchase_histories)
    db_table.total_price = total_price
    db.flush()

    # 로그 옮기기
    for log in db_log_histories:
        db_log = TablePurchaseLog(
            table_id=db_table.id,
            item_id=log.item_id,
            set_menu_id=log.set_menu_id,
            item_name=log.item_name,
            batch_id=log.batch_id,
            user_id=log.user_id,
            user_name=log.user_name,
            quantity=log.quantity,
            unit_price=log.unit_price,
            total_price=log.quantity * log.unit_price,
        )
        db.add(db_log)
        db.flush()
    # 기존 로그 없애기
    for log in db_log_histories:
        db.delete(log)
    db_table.purchase_summary = db_history.purchase_summary
    db_history.re_registered_at = datetime.now(UTC)
    db_history.re_registered_table_id = db_table.id
    db.delete(db_history)
    db.commit()
    return True


# ========================
# NOTIFICATION
# ========================
def create_timer_notification(
    db: Session,
    table: TableMaster,
):
    db_table = get_table(db, table.id)

    db_notification = Notification(
        company_id=db_table.company_id,
        title=f"타이머 만료",
        body=f"{db_table.tablename}번 테이블 타이머가 만료 되었습니다.",
        type="TIMEOUT",
    )

    db.add(db_notification)
    return db_notification


def get_notification_by_company(
    db: Session,
    company_id: str,
    start_time: datetime,
    end_time: datetime,
):
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=KST)
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=KST)

    start_time = start_time.astimezone(UTC)
    end_time = end_time.astimezone(UTC)

    return (
        db.query(Notification)
        .filter(
            Notification.company_id == company_id,
            Notification.created_at >= start_time,
            Notification.created_at <= end_time,
        )
        .order_by(Notification.created_at.desc())
        .all()
    )


# ========================
# RESET
# ========================


def reset_daily_state(db: Session):
    try:
        # 아직 사용 중인 테이블 아웃 처리(히스토리)
        db_table = db.query(TableMaster).filter(TableMaster.status == "inuse").all()
        for table in db_table:
            try:
                table_out(db, table.id, closed_reason="daily_reset")
            except Exception as e:
                db.rollback()
                print(f"[Daily reset error]: table_id: {table.id}, e: {e}")

        # 재등록용 로그 히스토리 초기화
        db.query(LogHistory).delete(synchronize_session=False)

        # 현재 주문 로그 초기화
        db.query(TablePurchaseLog).delete(synchronize_session=False)

        # 예약 구매 내역 먼저 삭제
        db.query(ReservationPurchase).delete(synchronize_session=False)

        # 예약 삭제
        db.query(Reservation).delete(synchronize_session=False)

        # 현재 테이블 구매 내역 삭제
        db.query(TablePurchase).delete(synchronize_session=False)
        db.query(TableTextPurchase).delete(synchronize_session=False)

        now_kst = datetime.now(KST)
        companies = db.query(Company).all()

        # 회사별 마감 시각을 적용해 테이블 마스터 초기화
        for company in companies:
            bid_end_at = datetime.combine(
                now_kst.date(),
                company.bid_end_at,
                tzinfo=KST,
            )
            db.query(TableMaster).filter(TableMaster.company_id == company.id).update(
                {
                    TableMaster.status: "available",
                    TableMaster.customer: "",
                    TableMaster.phonenumber: "",
                    TableMaster.persons: 0,
                    TableMaster.remark: "",
                    TableMaster.total_price: 0,
                    TableMaster.base_price: 0,
                    TableMaster.purchase_summary: [],
                    TableMaster.registered_at: None,
                    TableMaster.user_id: None,
                    TableMaster.user_name: None,
                    TableMaster.is_reserved: False,
                    TableMaster.timer_started_at: None,
                    TableMaster.timer_end_at: None,
                    TableMaster.timer_alert_sent_at: None,
                    TableMaster.bid_end_at: bid_end_at,
                    TableMaster.has_reservations: False,
                    TableMaster.reserved_at: None,
                    TableMaster.from_bid: False
                },
                synchronize_session=False,
            )

        db.commit()
        return True

    except Exception:
        db.rollback()
        raise


# ========================
# MOVE
# ========================
def move_table(db: Session, from_table_id: str, to_table_id: str):
    db_from = get_table(db, from_table_id)
    db_to = get_table(db, to_table_id)

    if db_from.status == "available":
        return "FROM TABLE NOT USING"
    if db_to.status == "inuse":
        return "TO TABLE ALREADY IN USE"
    # 확정 예약(is_reserved)이 걸린 테이블로는 옮기지 않는다
    if db_to.is_reserved:
        return "TO TABLE RESERVED"
    from_table_purchases = get_purchases_by_table(db, from_table_id)
    from_text_purchases = get_text_purchases_by_table(db, from_table_id)

    for purchase in from_table_purchases:
        purchase.table_id = to_table_id
    for purchase in from_text_purchases:
        purchase.table_id = to_table_id

    db_to.customer = db_from.customer
    db_to.persons = db_from.persons
    db_to.phonenumber = db_from.phonenumber
    db_to.purchase_summary = db_from.purchase_summary
    if db_from.remark == "" or db_from.remark is None:
        db_to.remark = f"{db_from.tablename}에서 이동"
    else:
        db_to.remark = f"{db_from.remark}\n{db_from.tablename}에서 이동"
    db_to.status = db_from.status
    db_to.registered_at = db_from.registered_at
    db_to.total_price = db_from.total_price
    db_to.base_price = db_from.base_price
    db_to.from_bid = db_from.from_bid
    db_to.timer_started_at = db_from.timer_started_at
    db_to.timer_alert_sent_at = db_from.timer_alert_sent_at
    db_to.timer_end_at = db_from.timer_end_at
    db_to.user_id = db_from.user_id
    db_to.user_name = db_from.user_name

    db.add(db_to)
    db.flush()

    db_from.customer = ""
    db_from.is_reserved = False
    db_from.persons = 0
    db_from.phonenumber = ""
    db_from.purchase_summary = []
    db_from.remark = ""
    db_from.status = "available"
    db_from.registered_at = None
    db_from.total_price = 0
    db_from.base_price = 0
    db_from.from_bid = False
    db_from.timer_started_at = None
    db_from.timer_alert_sent_at = None
    db_from.timer_end_at = None
    db_from.user_id = None
    db_from.user_name = None

    db.add(db_from)
    db.flush()

    from_table_logs = get_purchase_logs(db, from_table_id)
    for log in from_table_logs:
        log.table_id = to_table_id

    db.commit()
    return db_to


# ========================
# LOGHISTORY
# ========================
def create_log_history(
    db: Session,
    log_history: LogHistoryCreate,
):
    db_log_history = LogHistory(
        id=log_history.id,
        history_id=log_history.history_id,
        item_id=log_history.item_id,
        item_name=log_history.item_name,
        quantity=log_history.quantity,
        unit_price=log_history.unit_price,
    )
    db.add(db_log_history)
    db.commit()
    return db_log_history


def get_log_histories(
    db: Session,
    history_id: int,
):
    return db.query(LogHistory).filter(LogHistory.history_id == history_id).all()


# ========================
# SET MENU
# ========================
def create_set_menu(db: Session, set_menu: SetMenuCreate):

    if not set_menu.items:
        return None

    item_ids = [item.item_id for item in set_menu.items]

    db_items = (
        db.query(Item)
        .filter(
            Item.id.in_(item_ids), Item.company_id == set_menu.company_id
        )  # db에서는 in_()
        .all()
    )
    items_by_id = {item.id: item for item in db_items}

    if len(items_by_id) != len(set(item_ids)):
        return "ITEM NOT FOUND"

    db_set_menu = SetMenu(
        company_id=set_menu.company_id,
        set_name=set_menu.set_name,
        set_price=set_menu.set_price,
        is_active=set_menu.is_active,
        has_mixer=set_menu.has_mixer,
    )

    db.add(db_set_menu)
    db.flush()

    for item in set_menu.items:
        db.add(
            SetMenuItem(
                set_menu_id=db_set_menu.id,
                item_id=item.item_id,
                quantity=item.quantity,
            )
        )

    db.commit()
    db.refresh(db_set_menu)
    return db_set_menu


def get_set_menu(db: Session, set_menu_id: int, company_id: str):
    return (
        db.query(SetMenu)
        .filter(SetMenu.id == set_menu_id, SetMenu.company_id == company_id)
        .first()
    )


def get_set_menus_by_company(db: Session, company_id: str):
    return db.query(SetMenu).filter(SetMenu.company_id == company_id).all()


def update_set_menu(
    db: Session, set_menu_id: int, company_id: str, set_menu_update: SetMenuUpdate
):

    db_set_menu = get_set_menu(db, set_menu_id, company_id)
    if db_set_menu is None:
        return "SET MENU NOT FOUND"

    # 아이템에 변경사항 있는지 확인
    if set_menu_update.items is not None:
        # 구성품 비었나 검사
        if not set_menu_update.items:  # []가 오면 오류.
            return "EMPTY UPDATE ITEM"

        item_ids = [item.item_id for item in set_menu_update.items]

        db_items = (
            db.query(Item)
            .filter(
                Item.id.in_(item_ids),
                Item.company_id == company_id,
            )
            .all()
        )

        if len(db_items) != len(set(item_ids)):
            return "ITEM NOT FOUND"

        db_set_menu.set_menu_items.clear()  # 연결된 아이템 다 지우고 (delete-orphan이라서 가능)
        db_set_menu.set_menu_items.extend(
            SetMenuItem(
                item_id=item.item_id,
                quantity=item.quantity,
            )
            for item in set_menu_update.items
        )

    update_data = set_menu_update.model_dump(
        exclude_unset=True, exclude={"items"}
    )  # items라는 거는 models.py에 없으니까.

    for key, value in update_data.items():
        setattr(db_set_menu, key, value)

    db.commit()
    db.refresh(db_set_menu)
    return db_set_menu


# ========================
# SET MENU ITEMS
# ========================
def get_set_menu_items_by_company(
    db: Session,
    company_id: str,
):
    return (
        db.query(SetMenuItem)
        .join(SetMenu, SetMenuItem.set_menu_id == SetMenu.id)
        .filter(SetMenu.company_id == company_id)
        .all()
    )


def get_set_menu_item(db: Session, set_menu_item_id: int):
    return db.query(SetMenuItem).filter(SetMenuItem.id == set_menu_item_id).first()


def create_set_menu_item(
    db: Session,
    set_menu_item: SetMenuItemCreate,
):
    db_set_menu_items = SetMenuItem(
        item_id=set_menu_item.item_id,
        set_menu_id=set_menu_item.set_menu_id,
        quantity=set_menu_item.quantity,
    )
    db.add(db_set_menu_items)
    db.commit()
    db.refresh(db_set_menu_items)
    return db_set_menu_items


def get_set_menu_items_by_set_menu(db: Session, set_menu_id: int):
    rows = (
        db.query(Item.item_name, SetMenuItem.quantity)
        .join(SetMenuItem, SetMenuItem.item_id == Item.id)
        .filter(SetMenuItem.set_menu_id == set_menu_id)
        .all()
    )
    return ", ".join(f"{item_name} {quantity}" for item_name, quantity in rows)


# ========================
# CHAT
# ========================

DEFAULT_CHAT_ROOM_NAME = "전체"


class ChatError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def get_default_chat_room(db: Session, company_id: str):
    return (
        db.query(ChatRoom)
        .filter(ChatRoom.company_id == company_id, ChatRoom.is_default.is_(True))
        .first()
    )


def add_user_to_default_chat_room(db: Session, company_id: str, user_id: str):
    # 커밋은 호출한 쪽(매장 생성/입사)의 트랜잭션에서 한다.
    db_room = get_default_chat_room(db, company_id)
    if db_room is None:
        db_room = ChatRoom(
            company_id=company_id,
            name=DEFAULT_CHAT_ROOM_NAME,
            is_default=True,
            created_by=user_id,
        )
        db.add(db_room)
        db.flush()

    exists = (
        db.query(ChatRoomMember)
        .filter(ChatRoomMember.room_id == db_room.id, ChatRoomMember.user_id == user_id)
        .first()
    )
    if exists is None:
        db.add(ChatRoomMember(room_id=db_room.id, user_id=user_id))
    return db_room


def remove_user_chat_memberships(
    db: Session, user_id: str, keep_company_id: Optional[str] = None
):
    # 커밋은 호출한 쪽에서 한다.
    room_ids = db.query(ChatRoom.id)
    if keep_company_id is not None:
        room_ids = room_ids.filter(ChatRoom.company_id != keep_company_id)
    (
        db.query(ChatRoomMember)
        .filter(
            ChatRoomMember.user_id == user_id,
            ChatRoomMember.room_id.in_(room_ids.scalar_subquery()),
        )
        .delete(synchronize_session=False)
    )


def get_chat_room_for_member(db: Session, room_id: int, user: User):
    db_room = db.query(ChatRoom).filter(ChatRoom.id == room_id).first()
    if db_room is None or db_room.company_id != user.company_id:
        raise ChatError(404, "Chat room not found")

    db_member = (
        db.query(ChatRoomMember)
        .filter(ChatRoomMember.room_id == room_id, ChatRoomMember.user_id == user.id)
        .first()
    )
    if db_member is None:
        raise ChatError(403, "Not a member of this chat room")
    return db_room, db_member


def _get_company_staff(db: Session, company_id: str, user_ids: list[str]):
    if not user_ids:
        return []
    return (
        db.query(User)
        .filter(
            User.id.in_(user_ids),
            User.company_id == company_id,
            User.role.isnot(None),
            User.role != "customer",
        )
        .all()
    )


def get_user_chat_rooms(db: Session, user: User):
    rows = (
        db.query(ChatRoom, ChatRoomMember.last_read_message_id)
        .join(ChatRoomMember, ChatRoomMember.room_id == ChatRoom.id)
        .filter(
            ChatRoomMember.user_id == user.id,
            ChatRoom.company_id == user.company_id,
        )
        .all()
    )
    if not rows:
        return []

    room_ids = [room.id for room, _ in rows]

    member_counts = dict(
        db.query(ChatRoomMember.room_id, func.count())
        .filter(ChatRoomMember.room_id.in_(room_ids))
        .group_by(ChatRoomMember.room_id)
        .all()
    )

    unread_counts = dict(
        db.query(ChatMessage.room_id, func.count(ChatMessage.id))
        .join(
            ChatRoomMember,
            and_(
                ChatRoomMember.room_id == ChatMessage.room_id,
                ChatRoomMember.user_id == user.id,
            ),
        )
        .filter(
            ChatMessage.room_id.in_(room_ids),
            ChatMessage.id > ChatRoomMember.last_read_message_id,
            ChatMessage.deleted_at.is_(None),
            (ChatMessage.sender_id.is_(None)) | (ChatMessage.sender_id != user.id),
        )
        .group_by(ChatMessage.room_id)
        .all()
    )

    last_ids = (
        db.query(func.max(ChatMessage.id))
        .filter(ChatMessage.room_id.in_(room_ids))
        .group_by(ChatMessage.room_id)
        .scalar_subquery()
    )
    last_messages = {
        message.room_id: message
        for message in db.query(ChatMessage).filter(ChatMessage.id.in_(last_ids)).all()
    }

    result = []
    for room, last_read_message_id in rows:
        result.append(
            {
                "room": room,
                "member_count": member_counts.get(room.id, 0),
                "unread_count": unread_counts.get(room.id, 0),
                "last_read_message_id": last_read_message_id,
                "last_message": last_messages.get(room.id),
            }
        )

    # 기본 방을 먼저, 그 다음 최근 메시지 순
    result.sort(
        key=lambda r: (
            not r["room"].is_default,
            -(r["last_message"].id if r["last_message"] else 0),
            r["room"].id,
        )
    )
    return result


def create_chat_room(db: Session, user: User, name: str, member_ids: list[str]):
    other_ids = sorted({uid for uid in member_ids if uid != user.id})
    staff = _get_company_staff(db, user.company_id, other_ids)
    if len(staff) != len(other_ids):
        raise ChatError(403, "Some users are not in this company")

    db_room = ChatRoom(
        company_id=user.company_id,
        name=name.strip(),
        is_default=False,
        created_by=user.id,
    )
    db.add(db_room)
    db.flush()

    for uid in [user.id, *other_ids]:
        db.add(ChatRoomMember(room_id=db_room.id, user_id=uid))

    db.commit()
    db.refresh(db_room)
    return db_room, [user.id, *other_ids]


def rename_chat_room(db: Session, room_id: int, user: User, name: str):
    db_room, _ = get_chat_room_for_member(db, room_id, user)
    db_room.name = name.strip()
    db.commit()
    db.refresh(db_room)
    return db_room


def get_chat_room_members(db: Session, room_id: int, user: User):
    get_chat_room_for_member(db, room_id, user)
    return (
        db.query(ChatRoomMember, User)
        .join(User, User.id == ChatRoomMember.user_id)
        .filter(ChatRoomMember.room_id == room_id)
        .order_by(ChatRoomMember.joined_at)
        .all()
    )


def add_chat_room_members(db: Session, room_id: int, user: User, user_ids: list[str]):
    db_room, _ = get_chat_room_for_member(db, room_id, user)
    target_ids = sorted(set(user_ids))

    staff = _get_company_staff(db, user.company_id, target_ids)
    if len(staff) != len(target_ids):
        raise ChatError(403, "Some users are not in this company")

    existing = (
        db.query(User.username)
        .join(ChatRoomMember, ChatRoomMember.user_id == User.id)
        .filter(ChatRoomMember.room_id == room_id, User.id.in_(target_ids))
        .all()
    )
    if existing:
        names = ", ".join(name for (name,) in existing)
        raise ChatError(409, f"Already a member: {names}")

    for uid in target_ids:
        db.add(ChatRoomMember(room_id=room_id, user_id=uid))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ChatError(409, "Already a member")
    return db_room, target_ids


def leave_chat_room(db: Session, room_id: int, user: User):
    db_room, db_member = get_chat_room_for_member(db, room_id, user)
    if db_room.is_default:
        raise ChatError(400, "Cannot leave the default chat room")
    db.delete(db_member)
    db.commit()
    return db_room


def get_chat_messages(
    db: Session,
    room_id: int,
    user: User,
    before_id: Optional[int] = None,
    after_id: Optional[int] = None,
    limit: int = 50,
):
    get_chat_room_for_member(db, room_id, user)
    query = db.query(ChatMessage).filter(ChatMessage.room_id == room_id)

    if after_id is not None:
        # 재연결/신호 수신 시 누락분: 오래된 것부터
        return (
            query.filter(ChatMessage.id > after_id)
            .order_by(ChatMessage.id.asc())
            .limit(limit)
            .all()
        )

    if before_id is not None:
        query = query.filter(ChatMessage.id < before_id)
    rows = query.order_by(ChatMessage.id.desc()).limit(limit).all()
    rows.reverse()
    return rows


def _find_message_by_client_id(db: Session, user_id: str, client_msg_id: Optional[str]):
    if not client_msg_id:
        return None
    return (
        db.query(ChatMessage)
        .filter(
            ChatMessage.sender_id == user_id,
            ChatMessage.client_msg_id == client_msg_id,
        )
        .first()
    )


def create_chat_message(
    db: Session,
    room_id: int,
    user: User,
    message_type: str,
    body: Optional[str] = None,
    client_msg_id: Optional[str] = None,
    file_path: Optional[str] = None,
    file_name: Optional[str] = None,
    file_size: Optional[int] = None,
    content_type: Optional[str] = None,
):
    """(message, created) 반환. 같은 client_msg_id로 재전송하면 기존 메시지를 돌려준다."""
    db_room, _ = get_chat_room_for_member(db, room_id, user)

    duplicate = _find_message_by_client_id(db, user.id, client_msg_id)
    if duplicate is not None:
        if duplicate.room_id != db_room.id:
            raise ChatError(409, "Duplicate client_msg_id")
        return duplicate, False

    db_message = ChatMessage(
        room_id=db_room.id,
        sender_id=user.id,
        sender_name=(user.username or "")[:50],
        message_type=message_type,
        body=body,
        client_msg_id=client_msg_id,
        file_path=file_path,
        file_name=file_name,
        file_size=file_size,
        content_type=content_type,
    )
    db.add(db_message)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = _find_message_by_client_id(db, user.id, client_msg_id)
        if duplicate is not None and duplicate.room_id == db_room.id:
            return duplicate, False
        raise
    db.refresh(db_message)
    return db_message, True


def delete_chat_message(db: Session, message_id: int, user: User):
    """삭제된 메시지와 지울 Storage 경로를 반환한다."""
    db_message = db.query(ChatMessage).filter(ChatMessage.id == message_id).first()
    if db_message is None:
        raise ChatError(404, "Message not found")

    db_room, _ = get_chat_room_for_member(db, db_message.room_id, user)
    if db_message.sender_id != user.id and user.role not in {"owner", "admin"}:
        raise ChatError(403, "Permission denied")
    if db_message.deleted_at is not None:
        return db_message, None

    file_path = db_message.file_path
    db_message.deleted_at = utc_now()
    db_message.body = None
    db_message.file_path = None
    db.commit()
    db.refresh(db_message)
    return db_message, file_path


def update_chat_read_state(db: Session, room_id: int, user: User, last_read_message_id: int):
    _, db_member = get_chat_room_for_member(db, room_id, user)
    if last_read_message_id > db_member.last_read_message_id:
        db_member.last_read_message_id = last_read_message_id
        db.commit()
        db.refresh(db_member)
    return db_member


def get_chat_push_targets(db: Session, room_id: int, sender_id: str):
    return (
        db.query(User.id, User.fcmtoken)
        .join(ChatRoomMember, ChatRoomMember.user_id == User.id)
        .filter(
            ChatRoomMember.room_id == room_id,
            User.id != sender_id,
            User.fcmtoken.isnot(None),
            User.is_push_on.isnot(False),
        )
        .all()
    )
