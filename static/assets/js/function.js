$(document).ready(function () {
    const Toast = Swal.mixin({
        toast: true,
        position: "top",
        showConfirmButton: false,
        timer: 2000,
        timerProgressBar: true,
        didOpen: (toast) => {
            toast.onmouseenter = Swal.stopTimer;
            toast.onmouseleave = Swal.resumeTimer;
        },
    });
    // Django yêu cầu token này ở mọi request ghi dữ liệu. Cookie được tạo trong partials/base.html.
    function csrfHeaders() {
        const cookie = document.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
        return { "X-CSRFToken": cookie ? decodeURIComponent(cookie.slice("csrftoken=".length)) : "" };
    }

    $(document).on("click", ".add_to_cart", function () {
        const button_el = $(this);
        const id = button_el.attr("data-id");
        const qty = $(".quantity").val();
        const size = $("input[name='size']:checked").val();
        const color = $("input[name='color']:checked").val();

        $.ajax({
            url: "/add_to_cart/",
            method: "POST",
            headers: csrfHeaders(),
            data: {
                id: id,
                qty: qty,
                size: size,
                color: color,
            },
            beforeSend: function () {
                button_el.html('Adding To Cart <i class="fas fa-spinner fa-spin ms-2"></i>');
            },
            success: function (response) {
                console.log(response);
                Toast.fire({
                    icon: "success",
                    title: response.message,
                });
                button_el.html('Added To Cart <i class="fas fa-check-circle ms-2"></i>');
                $(".total_cart_items").text(response.total_cart_items);
            },
            error: function (xhr, status, error) {
                button_el.html('Add To Cart <i class="fas fa-shopping-cart ms-2"></i>');

                console.log("Error Status: " + xhr.status); // Logs the status code, e.g., 400
                console.log("Response Text: " + xhr.responseText); // Logs the actual response text (JSON string)

                // Try parsing the JSON response
                try {
                    let errorResponse = JSON.parse(xhr.responseText);
                    console.log("Error Message: " + errorResponse.error); // Logs "Missing required parameters"
                    Toast.fire({
                        icon: "error",
                        title: errorResponse.error,
                    });
                } catch (e) {
                    console.log("Could not parse JSON response");
                }

                // Optionally show an alert or display the error message in the UI
                console.log("Error: " + xhr.status + " - " + error);
            },
        });
    });

    $(document).on("click", ".update_cart_qty", function () {
        const button_el = $(this);
        const update_type = button_el.attr("data-update_type");
        const item_id = button_el.attr("data-item_id");
        const qty_input = $(".item-qty-" + item_id);
        const current_qty = parseInt(qty_input.val());
        const qty = update_type === "increase" ? current_qty + 1 : current_qty - 1;

        if (qty < 1) {
            return;
        }

        // Chỉ gửi mã dòng và số lượng, nên size và color của dòng được giữ nguyên.
        $.ajax({
            url: "/update_cart_item/",
            method: "POST",
            headers: csrfHeaders(),
            data: {
                item_id: item_id,
                qty: qty,
            },
            beforeSend: function () {
                button_el.prop("disabled", true).html('<i class="fas fa-spinner fa-spin"></i>');
            },
            success: function (response) {
                qty_input.val(qty);
                Toast.fire({
                    icon: "success",
                    title: response.message,
                });
                $(".item_sub_total_" + item_id).text(response.item_sub_total);
                $(".cart_sub_total").text(response.cart_sub_total);
            },
            error: function (xhr) {
                Toast.fire({
                    icon: "error",
                    title: (xhr.responseJSON && xhr.responseJSON.error) || "Could not update the cart",
                });
            },
            complete: function () {
                button_el.prop("disabled", false).html(update_type === "increase" ? "+" : "-");
            },
        });
    });

    $(document).on("click", ".delete_cart_item", function () {
        const button_el = $(this);
        const item_id = button_el.attr("data-item_id");

        $.ajax({
            url: "/delete_cart_item/",
            method: "POST",
            headers: csrfHeaders(),
            data: {
                item_id: item_id,
            },
            beforeSend: function () {
                button_el.html('<i class="fas fa-spinner fa-spin"></i>');
            },
            success: function (response) {
                Toast.fire({
                    icon: "success",
                    title: response.message,
                });
                $(".total_cart_items").text(response.total_cart_items);
                $(".cart_sub_total").text(response.cart_sub_total);
                $(".item_div_" + item_id).addClass("d-none");
            },
            error: function (xhr, status, error) {
                console.log("Error Status: " + xhr.status);
                console.log("Response Text: " + xhr.responseText);
                try {
                    let errorResponse = JSON.parse(xhr.responseText);
                    console.log("Error Message: " + errorResponse.error);
                    alert(errorResponse.error);
                } catch (e) {
                    console.log("Could not parse JSON response");
                }
                console.log("Error: " + xhr.status + " - " + error);
            },
        });
    });

    const fetchCountry = () => {
        fetch("https://api.ipregistry.co/?key=tryout")
            .then(function (response) {
                return response.json();
            })
            .then(function (payload) {
                console.log(payload.location.country.name + ", " + payload.location.city);
            });
    };
    fetchCountry();

    $(document).on("change", ".search-filter, .category-filter, .rating-filter, input[name='price-filter'], input[name='items-display'], .size-filter, .colors-filter", function () {
        let filters = {
            categories: [],
            rating: [],
            colors: [],
            sizes: [],
            prices: "",
            display: "",
            searchFilter: "",
        };

        $(".category-filter:checked").each(function () {
            filters.categories.push($(this).val());
        });

        $(".rating-filter:checked").each(function () {
            filters.rating.push($(this).val());
        });

        $(".size-filter:checked").each(function () {
            filters.sizes.push($(this).val());
        });

        $(".colors-filter:checked").each(function () {
            filters.colors.push($(this).val());
        });

        filters.display = $("input[name='items-display']:checked").val();
        filters.prices = $("input[name='price-filter']:checked").val();
        filters.searchFilter = $("input[name='search-filter']").val();

        console.log(filters);

        $.ajax({
            url: "/filter_products/",
            method: "GET",
            data: filters,
            success: function (response) {
                // Replace product list with the filtered products
                $("#products-list").html(response.html);
                $(".product_count").html(response.product_count);
            },
            error: function (error) {
                console.log("Error fetching filtered products:", error);
            },
        });
    });

    $(document).on("click", ".reset_shop_filter_btn", function () {
        let filters = {
            categories: [],
            rating: [],
            colors: [],
            sizes: [],
            prices: "",
            display: "",
            searchFilter: "",
        };

        $(".category-filter:checked").each(function () {
            $(this).prop("checked", false);
        });

        $(".rating-filter:checked").each(function () {
            $(this).prop("checked", false);
        });

        $(".size-filter:checked").each(function () {
            $(this).prop("checked", false);
        });

        $(".colors-filter:checked").each(function () {
            $(this).prop("checked", false);
        });

        $("input[name='items-display']").each(function () {
            $(this).prop("checked", false);
        });

        $("input[name='price-filter']").each(function () {
            $(this).prop("checked", false);
        });

        $("input[name='search-filter']").val("");

        Toast.fire({ icon: "success", title: "Filter Reset Successfully" });

        $.ajax({
            url: "/filter_products/",
            method: "GET",
            data: filters,
            success: function (response) {
                // Replace product list with the filtered products
                $("#products-list").html(response.html);
                $(".product_count").html(response.product_count);
            },
            error: function (error) {
                console.log("Error fetching filtered products:", error);
            },
        });
    });

    $(document).on("click", ".add_to_wishlist", function () {
        const button = $(this);
        const product_id = button.attr("data-product_id");
        console.log(product_id);

        $.ajax({
            url: `/customer/add_to_wishlist/${product_id}/`,
            method: "POST",
            headers: csrfHeaders(),
            beforeSend: function () {
                button.html("<i class='fas fa-spinner fa-spin text-gray'></i>");
            },
            success: function (response) {
                button.html("<i class='fas fa-heart text-danger'></i>");
                console.log(response);
                if (response.message === "User is not logged in") {
                    button.html("<i class='fas fa-heart text-gray'></i>");

                    Toast.fire({
                        icon: "warning",
                        title: response.message,
                    });
                } else {
                    button.html("<i class='fas fa-heart text-danger'></i>");
                    Toast.fire({
                        icon: "success",
                        title: response.message,
                    });
                }
            },
        });
    });
});
