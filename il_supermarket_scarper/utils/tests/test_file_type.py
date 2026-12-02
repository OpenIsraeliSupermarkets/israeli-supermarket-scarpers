from il_supermarket_scarper.utils import FileTypesFilters


def test_file_type():
    """test prasing file name to enum"""
    assert (
        FileTypesFilters.get_type_from_file("Price7290058108879-339-202409181941")
        == FileTypesFilters.PRICE_FILE
    )
    assert (
        FileTypesFilters.get_type_from_file("PriceFull7290058108879-339-202409181041")
        == FileTypesFilters.PRICE_FULL_FILE
    )

    assert (
        FileTypesFilters.get_type_from_file("StoresFull7290058108879-000-202409181041")
        == FileTypesFilters.STORE_FILE
    )
    assert (
        FileTypesFilters.get_type_from_file("Promo7290058108879-336-202409181544")
        == FileTypesFilters.PROMO_FILE
    )
    assert (
        FileTypesFilters.get_type_from_file("PromoFull7290058108879-339-202409181149")
        == FileTypesFilters.PROMO_FULL_FILE
    )
    assert (
        FileTypesFilters.get_type_from_file("Proasdull7290058108879-339-202409181149")
        is None
    )


def test_null_file_keeps_its_type():
    """asking for a file type must not silently drop NULL files"""
    assert FileTypesFilters.is_file_from_type(
        "NULLPromo7291059100008-001-011-20261202-210018.gz",
        FileTypesFilters.PROMO_FILE.name,
    )
